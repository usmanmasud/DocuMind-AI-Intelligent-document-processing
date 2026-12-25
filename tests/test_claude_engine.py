"""Claude engine tests against a fake client (no network, no credentials needed)."""

import json
from types import SimpleNamespace

import pytest

from documind.db import Database
from documind.engines import EngineError
from documind.engines.claude_engine import ClaudeEngine, classification_schema, extraction_schema
from documind.pipeline import process_document
from documind.schemas import DOC_TYPES


def _response(payload, stop_reason="end_turn"):
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="thinking", thinking=""),
                                                             SimpleNamespace(type="text", text=json.dumps(payload))])


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def fake_client(*responses):
    messages = FakeMessages(responses)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def test_schemas_are_strict_objects():
    cls = classification_schema()
    assert cls["additionalProperties"] is False and set(cls["required"]) == set(cls["properties"])
    for key in DOC_TYPES:
        s = extraction_schema(key)
        inner = s["properties"]["fields"]
        assert inner["additionalProperties"] is False
        assert set(inner["required"]) == set(inner["properties"]) == {f.name for f in DOC_TYPES[key].fields}


def test_analyze_two_step_and_request_shape():
    client, messages = fake_client(
        _response({"doc_type": "invoice", "confidence": 0.93, "summary": "Invoice from Acme."}),
        _response({"fields": {"invoice_number": "INV-1", "issue_date": "2026-01-02", "due_date": None,
                              "vendor_name": "Acme", "customer_name": None, "po_number": None, "currency": "USD",
                              "subtotal": None, "tax": None, "total": "1,200.50", "line_items": None},
                   "uncertain_fields": ["vendor_name"]}),
    )
    engine = ClaudeEngine(client=client)
    result = engine.analyze("INVOICE INV-1 ...")
    assert result.doc_type == "invoice" and result.confidence == 0.93
    assert result.fields["total"] == 1200.50
    assert result.field_confidence["vendor_name"] == 0.6
    assert result.field_confidence["invoice_number"] == 0.95
    assert result.field_confidence["due_date"] == 0.0
    assert result.engine == "claude:claude-opus-5-5"

    first = messages.calls[0]
    assert first["model"] == "claude-opus-5-5"
    assert first["output_config"]["format"]["type"] == "json_schema"
    assert first["output_config"]["effort"] == "medium"
    assert first["fallbacks"] == "default" and first["betas"] == ["server-side-fallback-2026-07-01"]
    assert "thinking" not in first and "temperature" not in first
    assert "<document>" in first["messages"][0]["content"][0]["text"]
    assert messages.calls[1]["output_config"]["format"]["schema"] == extraction_schema("invoice")


def test_scanned_pdf_sent_as_document_block(tmp_path):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    client, messages = fake_client(
        _response({"doc_type": "other", "confidence": 0.5, "summary": "s"}),
        _response({"fields": {"title": "Scan"}, "uncertain_fields": []}),
    )
    ClaudeEngine(client=client).analyze("", pdf, "application/pdf")
    block = messages.calls[0]["messages"][0]["content"][0]
    assert block["type"] == "document" and block["source"]["media_type"] == "application/pdf"


def test_refusal_raises():
    client, _ = fake_client(_response({}, stop_reason="refusal"))
    with pytest.raises(EngineError, match="declined"):
        ClaudeEngine(client=client).analyze("text")


def test_unknown_type_falls_back_to_other():
    client, _ = fake_client(
        _response({"doc_type": "spaceship", "confidence": 2, "summary": "s"}),
        _response({"fields": {"title": "X"}, "uncertain_fields": []}),
    )
    r = ClaudeEngine(client=client).analyze("text")
    assert r.doc_type == "other" and r.confidence == 1.0


def test_pipeline_falls_back_to_rules_when_claude_fails(tmp_path, samples):
    import anthropic

    db = Database(tmp_path / "db.sqlite")
    src = samples / "invoice_acme_INV-2041.pdf"
    doc = db.create_document(filename=src.name, stored_path=str(src), media_type="application/pdf", sha256="x")
    err = anthropic.APIConnectionError(request=SimpleNamespace(method="POST", url="https://api.anthropic.com"))
    client, _ = fake_client(err)
    out = process_document(db, ClaudeEngine(client=client), doc["id"])
    assert out["status"] in {"processed", "needs_review"}
    assert out["doc_type"] == "invoice" and out["engine"] == "rules"
    assert any("offline rule engine" in n for n in out["notes"])
    db.close()
