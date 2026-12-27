"""DocuMind AI HTTP API and web app."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .compare import compare_documents
from .config import Settings
from .db import Database
from .ocr import ocr_available, ocr_version
from .engines import build_engine
from .persist import HubSync
from .pipeline import process_document, reevaluate
from .routing import OPERATORS, route, validate_rule
from .schemas import DOC_TYPES, coerce_value, doc_type_options, get_doc_type
from .text_extract import MEDIA_TYPES, SUPPORTED_EXTENSIONS
from .validation import validation_status

STATIC_DIR = Path(__file__).parent / "static"
LIST_EXCLUDE = {"text", "stored_path"}


class FieldUpdate(BaseModel):
    doc_type: str | None = None
    fields: dict[str, Any] | None = None
    actor: str = "reviewer"


class ReviewAction(BaseModel):
    actor: str = "reviewer"
    comment: str = ""


class CompareRequest(BaseModel):
    a: str
    b: str


class Condition(BaseModel):
    field: str
    op: str = "eq"
    value: Any = None


class RuleIn(BaseModel):
    name: str
    queue: str
    priority: int = 100
    enabled: bool = True
    conditions: list[Condition] = Field(default_factory=list)


class RuleTest(BaseModel):
    document_id: str
    rule: RuleIn | None = None


def _public(doc: dict[str, Any], full: bool = False) -> dict[str, Any]:
    if full:
        return {k: v for k, v in doc.items() if k != "stored_path"}
    return {k: v for k, v in doc.items() if k not in LIST_EXCLUDE}


def create_app(settings: Settings | None = None, engine: Any = None, hub: HubSync | None = None) -> FastAPI:
    settings = settings or Settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings.ensure_dirs()
    if hub is None and settings.hf_dataset:
        if settings.hf_token:
            hub = HubSync(settings.hf_dataset, settings.hf_token, settings.data_dir, settings.sync_interval)
        else:
            logging.getLogger("documind").error("DOCUMIND_HF_DATASET is set but no token: data will not be saved.")
    if hub is not None and not hub.enabled:
        hub.restore()  # must run before the database is opened
    db = Database(settings.db_path)
    if hub is not None:
        hub.attach(db)
    engine = engine or build_engine(settings)
    saving = hub is not None and hub.enabled
    ephemeral = settings.ephemeral or (not saving and (settings.on_hf_space or bool(settings.hf_dataset) or hub is not None))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if saving:
            hub.start()
        yield
        if hub is not None:
            hub.stop()

    app = FastAPI(title="DocuMind AI", version=__version__, lifespan=lifespan,
                  description="Read, extract, validate, classify, compare and route business documents.")
    app.state.db = db
    app.state.engine = engine
    app.state.settings = settings
    app.state.hub = hub

    def require_key(request: Request) -> None:
        if not settings.api_key:
            return
        supplied = request.headers.get("x-api-key", "")
        if not secrets.compare_digest(supplied, settings.api_key):
            raise HTTPException(401, "Missing or invalid API key (send it in the X-API-Key header).")

    def get_doc(doc_id: str) -> dict[str, Any]:
        doc = db.get_document(doc_id)
        if doc is None:
            raise HTTPException(404, "Document not found")
        return doc

    auth = [Depends(require_key)]

    # ------------------------------------------------------------ meta

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "engine": engine.name,
                "auth_required": bool(settings.api_key), "ocr": ocr_available(), "ocr_version": ocr_version(),
                "ephemeral_storage": ephemeral,
                "storage": "huggingface" if saving else ("temporary" if ephemeral else "disk"),
                "storage_error": hub.last_error if hub is not None else None}

    @app.get("/api/doc-types", dependencies=auth)
    def doc_types() -> list[dict[str, Any]]:
        return doc_type_options()

    @app.get("/api/stats", dependencies=auth)
    def stats() -> dict[str, Any]:
        return db.stats()

    # ------------------------------------------------------------ documents

    @app.post("/api/documents", status_code=202, dependencies=auth)
    async def upload(background: BackgroundTasks, files: list[UploadFile] = File(...)) -> dict[str, Any]:
        if not files:
            raise HTTPException(400, "No files uploaded")
        created, rejected = [], []
        limit = settings.max_upload_mb * 1024 * 1024
        for upload_file in files:
            name = Path(upload_file.filename or "document").name
            ext = Path(name).suffix.lower()
            if ext not in SUPPORTED_EXTENSIONS:
                rejected.append({"filename": name, "reason": f"Unsupported file type {ext or '(none)'}. "
                                                             f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"})
                continue
            data = await upload_file.read()
            if not data:
                rejected.append({"filename": name, "reason": "The file is empty."})
                continue
            if len(data) > limit:
                rejected.append({"filename": name, "reason": f"The file is larger than {settings.max_upload_mb} MB."})
                continue
            created.append(_enqueue(name, data, background))
        if not created:
            return JSONResponse(status_code=400, content={"documents": [], "rejected": rejected,
                                                          "detail": "; ".join(r["reason"] for r in rejected)})
        return {"documents": created, "rejected": rejected}

    def _enqueue(name: str, data: bytes, background: BackgroundTasks) -> dict[str, Any]:
        ext = Path(name).suffix.lower()
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)[-120:]
        stored = settings.upload_dir / f"{uuid.uuid4().hex}_{safe}"
        stored.write_bytes(data)
        doc = db.create_document(filename=name, stored_path=str(stored), media_type=MEDIA_TYPES.get(ext),
                                 size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        db.audit(doc["id"], "uploaded", detail={"filename": name, "size_bytes": len(data)})
        background.add_task(process_document, db, engine, doc["id"])
        return _public(doc)

    @app.get("/api/samples", dependencies=auth)
    def list_samples() -> list[str]:
        d = settings.samples_dir
        return sorted(p.name for p in d.iterdir() if p.suffix.lower() in SUPPORTED_EXTENSIONS) if d.is_dir() else []

    @app.post("/api/samples/load", status_code=202, dependencies=auth)
    def load_samples(background: BackgroundTasks) -> dict[str, Any]:
        names = list_samples()
        if not names:
            raise HTTPException(404, "No sample documents are available on this server")
        docs = [_enqueue(n, (settings.samples_dir / n).read_bytes(), background) for n in names]
        return {"documents": docs, "rejected": []}

    @app.get("/api/documents", dependencies=auth)
    def list_documents(status: str | None = None, queue: str | None = None, doc_type: str | None = None,
                       q: str | None = None, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict[str, Any]:
        docs, total = db.list_documents(status=status, queue=queue, doc_type=doc_type, search=q, limit=limit, offset=offset)
        return {"documents": [_public(d) for d in docs], "total": total, "limit": limit, "offset": offset}

    @app.get("/api/documents/{doc_id}", dependencies=auth)
    def get_document(doc_id: str) -> dict[str, Any]:
        doc = get_doc(doc_id)
        out = _public(doc, full=True)
        out["schema"] = next(t for t in doc_type_options() if t["key"] == get_doc_type(doc.get("doc_type")).key)
        return out

    @app.get("/api/documents/{doc_id}/file", dependencies=auth)
    def get_file(doc_id: str) -> FileResponse:
        doc = get_doc(doc_id)
        path = Path(doc["stored_path"])
        if not path.exists():
            raise HTTPException(410, "The original file is no longer stored")
        return FileResponse(path, media_type=doc.get("media_type") or "application/octet-stream",
                            filename=doc["filename"], content_disposition_type="inline")

    @app.patch("/api/documents/{doc_id}", dependencies=auth)
    def update_document(doc_id: str, body: FieldUpdate) -> dict[str, Any]:
        doc = get_doc(doc_id)
        if doc["status"] in {"queued", "processing"}:
            raise HTTPException(409, "The document is still being processed")
        doc_type = body.doc_type or doc.get("doc_type") or "other"
        if doc_type not in DOC_TYPES:
            raise HTTPException(422, f"Unknown document type '{doc_type}'")
        schema = get_doc_type(doc_type)
        current = doc.get("fields") or {}
        incoming = body.fields or {}
        unknown = set(incoming) - {f.name for f in schema.fields}
        if unknown:
            raise HTTPException(422, f"Unknown fields for {schema.label}: {', '.join(sorted(unknown))}")
        fields = {f.name: coerce_value(f, incoming[f.name]) if f.name in incoming else current.get(f.name) for f in schema.fields}
        changes = {k: {"from": current.get(k), "to": v} for k, v in fields.items() if current.get(k) != v}
        if doc_type != doc.get("doc_type"):
            changes["doc_type"] = {"from": doc.get("doc_type"), "to": doc_type}
        updated = reevaluate(db, doc, doc_type, fields)
        db.audit(doc_id, "fields_updated", actor=body.actor, detail=changes)
        return _public(updated, full=True)

    @app.post("/api/documents/{doc_id}/approve", dependencies=auth)
    def approve(doc_id: str, body: ReviewAction) -> dict[str, Any]:
        doc = get_doc(doc_id)
        if doc["status"] in {"queued", "processing", "failed"}:
            raise HTTPException(409, f"A document that is {doc['status']} cannot be approved")
        blocking = [i for i in doc.get("validation") or [] if i["severity"] == "error"]
        if blocking and not body.comment.strip():
            raise HTTPException(422, "This document has validation errors: add a comment explaining the override to approve it.")
        updated = db.update_document(doc_id, status="approved", reviewed_by=body.actor, review_comment=body.comment)
        db.audit(doc_id, "approved", actor=body.actor, detail={"comment": body.comment, "overrode_errors": len(blocking)})
        return _public(updated, full=True)  # type: ignore[arg-type]

    @app.post("/api/documents/{doc_id}/reject", dependencies=auth)
    def reject(doc_id: str, body: ReviewAction) -> dict[str, Any]:
        doc = get_doc(doc_id)
        if doc["status"] in {"queued", "processing"}:
            raise HTTPException(409, "The document is still being processed")
        if not body.comment.strip():
            raise HTTPException(422, "A reason is required to reject a document.")
        updated = db.update_document(doc_id, status="rejected", reviewed_by=body.actor, review_comment=body.comment)
        db.audit(doc_id, "rejected", actor=body.actor, detail={"comment": body.comment})
        return _public(updated, full=True)  # type: ignore[arg-type]

    @app.post("/api/documents/{doc_id}/reprocess", status_code=202, dependencies=auth)
    def reprocess(doc_id: str, background: BackgroundTasks) -> dict[str, Any]:
        doc = get_doc(doc_id)
        if doc["status"] in {"queued", "processing"}:
            raise HTTPException(409, "The document is already being processed")
        db.update_document(doc_id, status="queued")
        db.audit(doc_id, "reprocess_requested")
        background.add_task(process_document, db, engine, doc_id)
        return _public(db.get_document(doc_id))  # type: ignore[arg-type]

    @app.delete("/api/documents/{doc_id}", status_code=204, dependencies=auth)
    def delete_document(doc_id: str) -> Response:
        doc = get_doc(doc_id)
        Path(doc["stored_path"]).unlink(missing_ok=True)
        db.delete_document(doc_id)
        db.audit(doc_id, "deleted", detail={"filename": doc["filename"]})
        return Response(status_code=204)

    @app.get("/api/documents/{doc_id}/audit", dependencies=auth)
    def document_audit(doc_id: str) -> list[dict[str, Any]]:
        get_doc(doc_id)
        return db.audit_for(doc_id)

    @app.get("/api/documents/{doc_id}/export", dependencies=auth)
    def export_document(doc_id: str, format: str = Query("json", pattern="^(json|csv)$")) -> Response:
        doc = get_doc(doc_id)
        payload = {k: doc.get(k) for k in ("id", "filename", "doc_type", "confidence", "summary", "fields",
                                            "validation_status", "validation", "queue", "status", "processed_at")}
        stem = Path(doc["filename"]).stem
        if format == "json":
            return JSONResponse(payload, headers={"Content-Disposition": f'attachment; filename="{stem}.json"'})
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["field", "value"])
        for k, v in (doc.get("fields") or {}).items():
            if k == "line_items" and v:
                for i, item in enumerate(v, 1):
                    writer.writerow([f"line_item_{i}", f"{item.get('description')} | qty {item.get('quantity')} | "
                                                       f"unit {item.get('unit_price')} | amount {item.get('amount')}"])
            else:
                writer.writerow([k, "; ".join(v) if isinstance(v, list) else ("" if v is None else v)])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})

    @app.get("/api/export.csv", dependencies=auth)
    def export_all(status: str | None = None, queue: str | None = None, doc_type: str | None = None) -> Response:
        docs, _ = db.list_documents(status=status, queue=queue, doc_type=doc_type, limit=100000)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "filename", "doc_type", "confidence", "status", "queue", "validation_status",
                         "key_reference", "key_amount", "summary", "created_at"])
        for d in docs:
            f = d.get("fields") or {}
            ref = next((f.get(k) for k in ("invoice_number", "po_number", "claim_number", "title", "account_number") if f.get(k)), "")
            amount = next((f.get(k) for k in ("total", "claim_amount", "contract_value", "closing_balance") if f.get(k) is not None), "")
            writer.writerow([d["id"], d["filename"], d.get("doc_type"), d.get("confidence"), d["status"], d.get("queue"),
                             d.get("validation_status"), ref, amount, d.get("summary"), d["created_at"]])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="documind-export.csv"'})

    # ------------------------------------------------------------ compare

    @app.post("/api/compare", dependencies=auth)
    def compare(body: CompareRequest) -> dict[str, Any]:
        if body.a == body.b:
            raise HTTPException(422, "Choose two different documents to compare")
        a, b = get_doc(body.a), get_doc(body.b)
        for d in (a, b):
            if d["status"] in {"queued", "processing"}:
                raise HTTPException(409, f"{d['filename']} is still being processed")
        result = compare_documents(a, b)
        db.audit(None, "compared", detail={"a": body.a, "b": body.b})
        return result

    # ------------------------------------------------------------ queues & rules

    @app.get("/api/queues", dependencies=auth)
    def queues() -> list[dict[str, Any]]:
        counts: dict[str, dict[str, int]] = {}
        docs, _ = db.list_documents(limit=100000)
        for d in docs:
            if not d.get("queue"):
                continue
            c = counts.setdefault(d["queue"], {"total": 0, "open": 0})
            c["total"] += 1
            if d["status"] in {"needs_review", "processed"}:
                c["open"] += 1
        for r in db.list_rules():
            counts.setdefault(r["queue"], {"total": 0, "open": 0})
        return [{"queue": q, **c} for q, c in sorted(counts.items())]

    @app.get("/api/rules", dependencies=auth)
    def list_rules() -> dict[str, Any]:
        return {"rules": db.list_rules(), "operators": OPERATORS,
                "fields": ["doc_type", "confidence", "validation_status", "duplicate", "ocr", "filename"] +
                          sorted({f"fields.{f.name}" for t in DOC_TYPES.values() for f in t.fields if f.type != "line_items"})}

    def _check_rule(body: RuleIn) -> dict[str, Any]:
        rule = body.model_dump()
        errors = validate_rule(rule)
        if errors:
            raise HTTPException(422, "; ".join(errors))
        return rule

    @app.post("/api/rules", status_code=201, dependencies=auth)
    def create_rule(body: RuleIn) -> dict[str, Any]:
        rule = db.create_rule(_check_rule(body))
        db.audit(None, "rule_created", detail=rule)
        return rule

    @app.put("/api/rules/{rule_id}", dependencies=auth)
    def update_rule(rule_id: str, body: RuleIn) -> dict[str, Any]:
        if not db.get_rule(rule_id):
            raise HTTPException(404, "Rule not found")
        rule = db.update_rule(rule_id, _check_rule(body))
        db.audit(None, "rule_updated", detail=rule)
        return rule  # type: ignore[return-value]

    @app.delete("/api/rules/{rule_id}", status_code=204, dependencies=auth)
    def delete_rule(rule_id: str) -> Response:
        if not db.delete_rule(rule_id):
            raise HTTPException(404, "Rule not found")
        db.audit(None, "rule_deleted", detail={"id": rule_id})
        return Response(status_code=204)

    @app.post("/api/rules/test", dependencies=auth)
    def test_rule(body: RuleTest) -> dict[str, Any]:
        doc = get_doc(body.document_id)
        context = {"doc_type": doc.get("doc_type"), "confidence": doc.get("confidence"),
                   "validation_status": doc.get("validation_status") or validation_status(doc.get("validation") or []),
                   "fields": doc.get("fields") or {}, "filename": doc["filename"], "duplicate": bool(doc.get("duplicate_of"))}
        rules = db.list_rules()
        if body.rule is not None:
            candidate = _check_rule(body.rule)
            candidate["id"] = "__candidate__"
            rules = [candidate]
        queue, rule = route(context, rules)
        return {"queue": queue, "matched_rule": rule["name"] if rule else None, "matched": rule is not None}

    @app.get("/api/audit", dependencies=auth)
    def audit(limit: int = Query(100, ge=1, le=1000)) -> list[dict[str, Any]]:
        return db.audit_for(None, limit)

    # ------------------------------------------------------------ web app

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app


def get_app() -> FastAPI:
    return create_app()
