"""The processing pipeline: read -> classify -> extract -> validate -> route."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .db import Database, now
from .engines import Analysis, Engine, EngineError, RuleEngine
from .ocr import OCRError, needs_ocr, ocr_available, ocr_file
from .routing import REVIEW_QUEUES, route
from .text_extract import extract_text
from .validation import validate, validation_status

log = logging.getLogger("documind.pipeline")

DUPLICATE_KEYS = {"invoice": ("invoice_number", "vendor_name"), "insurance_claim": ("claim_number",),
                  "purchase_order": ("po_number",), "receipt": None}


def _status_for(queue: str, vstatus: str) -> str:
    return "needs_review" if queue in REVIEW_QUEUES or vstatus == "failed" else "processed"


OCR_NOTE = "Text was read from a scanned image with OCR (Tesseract). Check the extracted values against the original."
NATIVE_FOR_CLAUDE = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"}


def run_ocr(path: Path, text: str, pages: int, notes: list[str]) -> tuple[str, bool]:
    """OCR a document that has no text layer. Returns (text, ocr_used)."""
    if path.suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"}:
        return text, False
    if not needs_ocr(text, pages):
        return text, False
    if not ocr_available():
        notes.append("This document has no text layer and OCR is not installed, so nothing could be read. "
                     "Install Tesseract (free) to process scans and photos.")
        return text, False
    try:
        ocr_text, _ = ocr_file(path)
    except OCRError as e:
        notes.append(str(e))
        return text, False
    if not ocr_text.strip():
        notes.append("OCR found no readable text in this document.")
        return text, False
    notes.append(OCR_NOTE)
    return ocr_text, True


def evaluate(db: Database, doc: dict[str, Any], doc_type: str, confidence: float, fields: dict[str, Any],
             field_confidence: dict[str, float], ocr: bool = False) -> dict[str, Any]:
    """Validate, check for duplicates and route. Returns the column values to store."""
    issues = validate(doc_type, fields, field_confidence)
    duplicate_of = None
    ws = doc.get("workspace_id")
    exact = db.find_by_sha(ws, doc["sha256"], doc["id"]) if doc.get("sha256") else None
    if exact:
        duplicate_of = exact["id"]
        issues.append({"severity": "warning", "code": "duplicate_file",
                       "message": f"This exact file was already uploaded as {exact['filename']}.", "field": None})
    else:
        keys = DUPLICATE_KEYS.get(doc_type)
        if keys and fields.get(keys[0]):
            match = db.find_same_field(ws, doc_type, keys[0], fields[keys[0]], doc["id"])
            if match and all(match["fields"].get(k) == fields.get(k) for k in keys):
                duplicate_of = match["id"]
                issues.append({"severity": "error", "code": "possible_duplicate",
                               "message": f"Another {doc_type.replace('_', ' ')} has the same {keys[0].replace('_', ' ')} "
                                          f"({fields[keys[0]]}): {match['filename']}.", "field": keys[0]})
    vstatus = validation_status(issues)
    context = {"doc_type": doc_type, "confidence": confidence, "validation_status": vstatus, "fields": fields,
               "filename": doc.get("filename"), "duplicate": bool(duplicate_of), "ocr": ocr}
    queue, rule = route(context, db.list_rules(ws))
    return {
        "validation": issues,
        "validation_status": vstatus,
        "duplicate_of": duplicate_of,
        "queue": queue,
        "routing_rule": rule["name"] if rule else None,
        "status": _status_for(queue, vstatus),
    }


def process_document(db: Database, engine: Engine, doc_id: str) -> dict[str, Any] | None:
    doc = db.get_document(doc_id)
    if doc is None:
        return None
    db.update_document(doc_id, status="processing", error=None)
    ws = doc.get("workspace_id")
    db.audit(ws, doc_id, "processing_started", detail={"engine": engine.name})
    path = Path(doc["stored_path"])
    try:
        text, pages = extract_text(path)
        notes: list[str] = []
        ocr_used = False
        # Claude reads scans natively (and better); every other engine gets OCR text.
        if isinstance(engine, RuleEngine) or doc.get("media_type") not in NATIVE_FOR_CLAUDE:
            text, ocr_used = run_ocr(path, text, pages, notes)
        try:
            analysis: Analysis = engine.analyze(text, path, doc.get("media_type"))
        except EngineError as e:
            if isinstance(engine, RuleEngine):
                raise
            log.warning("Engine %s failed for %s: %s; falling back to rules", engine.name, doc_id, e)
            notes.append(f"AI engine unavailable ({e}). Processed with the offline rule engine instead.")
            if not ocr_used:
                text, ocr_used = run_ocr(path, text, pages, notes)
            analysis = RuleEngine().analyze(text, path, doc.get("media_type"))
        if ocr_used:
            analysis.engine += "+ocr"
            analysis.notes = [n for n in analysis.notes if "No machine-readable text" not in n]
        notes += analysis.notes
        doc = db.update_document(doc_id, text=text, page_count=pages)
        result = evaluate(db, doc, analysis.doc_type, analysis.confidence, analysis.fields,  # type: ignore[arg-type]
                          analysis.field_confidence, ocr=ocr_used)
        updated = db.update_document(
            doc_id,
            doc_type=analysis.doc_type,
            confidence=analysis.confidence,
            summary=analysis.summary,
            fields=analysis.fields,
            field_confidence=analysis.field_confidence,
            engine=analysis.engine,
            notes=notes,
            processed_at=now(),
            **result,
        )
        db.audit(ws, doc_id, "processed", detail={
            "doc_type": analysis.doc_type, "confidence": analysis.confidence, "queue": result["queue"],
            "validation_status": result["validation_status"], "engine": analysis.engine,
        })
        return updated
    except Exception as e:  # noqa: BLE001 - any failure must leave the document in a visible state
        log.exception("Processing failed for %s", doc_id)
        db.audit(ws, doc_id, "processing_failed", detail={"error": str(e)})
        return db.update_document(doc_id, status="failed", error=str(e) or e.__class__.__name__)


def reevaluate(db: Database, doc: dict[str, Any], doc_type: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Re-run validation and routing after a reviewer edits fields or changes the type."""
    conf = {k: 1.0 for k in fields}  # reviewer-confirmed values are trusted
    result = evaluate(db, doc, doc_type, 1.0, fields, conf)
    return db.update_document(doc["id"], doc_type=doc_type, fields=fields, field_confidence=conf,
                              confidence=1.0, **result)  # type: ignore[return-value]
