"""End-to-end API tests: upload -> process -> validate -> route -> review -> compare -> export."""

from __future__ import annotations

import csv
import io

from conftest import upload

EXPECTED_ROUTING = {
    "invoice_acme_INV-2041.pdf": ("invoice", "accounts-payable", "processed"),
    "invoice_bad_math_INV-9001.pdf": ("invoice", "exceptions", "needs_review"),
    "invoice_large_INV-3300.pdf": ("invoice", "finance-approval", "processed"),
    "purchase_order_PO-7781.pdf": ("purchase_order", "procurement", "processed"),
    "contract_msa_v1.pdf": ("contract", "legal-review", "processed"),
    "contract_msa_v2.pdf": ("contract", "legal-review", "processed"),
    "bank_statement_2026-10.pdf": ("bank_statement", "finance-ops", "processed"),
    "insurance_claim_CLM-55821.pdf": ("insurance_claim", "claims-investigation", "processed"),
    "insurance_claim_CLM-60114.docx": ("insurance_claim", "claims-processing", "processed"),
    "receipt_officemart.txt": ("receipt", "expenses", "processed"),
}


def text_samples(samples):
    """The samples with a text layer (scans need OCR, which is tested in test_ocr.py)."""
    return sorted(p for p in samples.iterdir() if not p.name.startswith("scanned_"))


def upload_all(client, samples):
    res = upload(client, *text_samples(samples))
    assert res.status_code == 202, res.text
    docs = res.json()["documents"]
    return {d["filename"]: d["id"] for d in docs}


def test_health_and_static(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["engine"] == "rules" and h["auth_required"] is False
    assert isinstance(h["ocr"], bool) and h["ephemeral_storage"] is False
    page = client.get("/")
    assert page.status_code == 200 and "DocuMind AI" in page.text
    assert client.get("/static/app.js").status_code == 200
    types = client.get("/api/doc-types").json()
    assert {t["key"] for t in types} >= {"invoice", "contract", "insurance_claim", "bank_statement"}


def test_full_batch_is_classified_validated_and_routed(client, samples):
    ids = upload_all(client, samples)
    assert len(ids) == len(EXPECTED_ROUTING)
    for name, (doc_type, queue, status) in EXPECTED_ROUTING.items():
        doc = client.get(f"/api/documents/{ids[name]}").json()
        assert doc["doc_type"] == doc_type, name
        assert doc["queue"] == queue, (name, doc["queue"], doc["validation"])
        assert doc["status"] == status, (name, doc["status"])
        assert doc["text"] and doc["summary"] and doc["processed_at"]
        assert "stored_path" not in doc
        assert doc["schema"]["key"] == doc_type

    bad = client.get(f"/api/documents/{ids['invoice_bad_math_INV-9001.pdf']}").json()
    assert bad["validation_status"] == "failed"
    assert {"total_mismatch", "line_item_math", "due_before_issue"} <= {i["code"] for i in bad["validation"]}

    listing = client.get("/api/documents").json()
    assert listing["total"] == 10 and "text" not in listing["documents"][0]
    assert client.get("/api/documents?doc_type=invoice").json()["total"] == 3
    assert client.get("/api/documents?queue=legal-review").json()["total"] == 2
    assert client.get("/api/documents?status=needs_review").json()["total"] == 1
    assert client.get("/api/documents?q=Okafor").json()["total"] == 1

    stats = client.get("/api/stats").json()
    assert stats["total_documents"] == 10 and stats["needs_review"] == 1
    assert stats["by_type"]["invoice"] == 3 and stats["straight_through_rate"] == 0.9
    assert stats["estimated_hours_saved"] > 0

    queues = {q["queue"]: q for q in client.get("/api/queues").json()}
    assert queues["exceptions"]["open"] == 1 and queues["legal-review"]["total"] == 2


def test_review_edit_fixes_validation_and_reroutes(client, samples):
    ids = upload_all(client, samples)
    doc_id = ids["invoice_bad_math_INV-9001.pdf"]

    # Approving with errors needs a justification; rejecting needs a reason.
    assert client.post(f"/api/documents/{doc_id}/approve", json={}).status_code == 422
    assert client.post(f"/api/documents/{doc_id}/reject", json={"comment": " "}).status_code == 422

    fix = {"fields": {
        "due_date": "2026-03-12", "total": 1944.0, "po_number": "PO-5000",
        "line_items": [{"description": "Advisory services", "quantity": 10, "unit_price": 150, "amount": 1500},
                       {"description": "Travel expenses", "quantity": 1, "unit_price": 300, "amount": 300}],
    }, "actor": "alice"}
    res = client.patch(f"/api/documents/{doc_id}", json=fix)
    assert res.status_code == 200, res.text
    doc = res.json()
    assert doc["validation_status"] != "failed", doc["validation"]
    assert doc["queue"] == "accounts-payable" and doc["status"] == "processed"
    assert doc["fields"]["total"] == 1944.0 and doc["confidence"] == 1.0

    res = client.post(f"/api/documents/{doc_id}/approve", json={"actor": "alice", "comment": "Corrected"})
    assert res.status_code == 200 and res.json()["status"] == "approved" and res.json()["reviewed_by"] == "alice"

    actions = [a["action"] for a in client.get(f"/api/documents/{doc_id}/audit").json()]
    assert actions[:3] == ["approved", "fields_updated", "processed"]
    edit = next(a for a in client.get(f"/api/documents/{doc_id}/audit").json() if a["action"] == "fields_updated")
    assert edit["actor"] == "alice" and edit["detail"]["total"] == {"from": 2100.0, "to": 1944.0}


def test_override_approval_and_rejection(client, samples):
    ids = upload_all(client, samples)
    bad = ids["invoice_bad_math_INV-9001.pdf"]
    res = client.post(f"/api/documents/{bad}/approve", json={"comment": "Vendor confirmed by phone"})
    assert res.status_code == 200 and res.json()["status"] == "approved"
    receipt = ids["receipt_officemart.txt"]
    res = client.post(f"/api/documents/{receipt}/reject", json={"comment": "Personal expense"})
    assert res.json()["status"] == "rejected" and res.json()["review_comment"] == "Personal expense"


def test_reclassify_and_bad_edits(client, samples):
    ids = upload_all(client, samples)
    rid = ids["receipt_officemart.txt"]
    assert client.patch(f"/api/documents/{rid}", json={"doc_type": "spaceship"}).status_code == 422
    assert client.patch(f"/api/documents/{rid}", json={"fields": {"nope": 1}}).status_code == 422
    doc = client.patch(f"/api/documents/{rid}", json={"doc_type": "invoice"}).json()
    assert doc["doc_type"] == "invoice"
    assert "missing_required" in {i["code"] for i in doc["validation"]}
    assert doc["queue"] == "exceptions"


def test_compare_contract_versions(client, samples):
    ids = upload_all(client, samples)
    res = client.post("/api/compare", json={"a": ids["contract_msa_v1.pdf"], "b": ids["contract_msa_v2.pdf"]})
    assert res.status_code == 200
    r = res.json()
    changed = {d["field"] for d in r["field_diffs"] if d["status"] == "changed"}
    assert {"expiration_date", "governing_law", "contract_value", "termination_notice_days", "auto_renewal", "payment_terms"} <= changed
    assert "effective_date" not in changed
    assert r["same_type"] and 0.7 < r["text_similarity"] < 1 and r["lines_added"] > 0
    assert r["match"] is None


def test_invoice_po_three_way_match(client, samples):
    ids = upload_all(client, samples)
    r = client.post("/api/compare", json={"a": ids["invoice_acme_INV-2041.pdf"], "b": ids["purchase_order_PO-7781.pdf"]}).json()
    assert r["match"]["overall"] == "pass", r["match"]
    r = client.post("/api/compare", json={"a": ids["invoice_large_INV-3300.pdf"], "b": ids["purchase_order_PO-7781.pdf"]}).json()
    assert r["match"]["overall"] == "fail"
    assert client.post("/api/compare", json={"a": "x", "b": "x"}).status_code == 422
    assert client.post("/api/compare", json={"a": "missing", "b": ids["contract_msa_v1.pdf"]}).status_code == 404


def test_duplicates_detected(client, samples):
    upload(client, samples / "invoice_acme_INV-2041.pdf")
    second = upload(client, samples / "invoice_acme_INV-2041.pdf").json()["documents"][0]
    doc = client.get(f"/api/documents/{second['id']}").json()
    assert doc["duplicate_of"]
    assert "duplicate_file" in {i["code"] for i in doc["validation"]}


def test_same_invoice_number_different_file_flags_duplicate(client, samples, tmp_path):
    upload(client, samples / "invoice_acme_INV-2041.pdf")
    resubmitted = tmp_path / "acme_resubmitted.txt"
    resubmitted.write_text("INVOICE\nAcme Industrial Supplies LLC\nInvoice Number: INV-2041\nInvoice Date: 2026-03-03\n"
                           "From: Acme Industrial Supplies LLC\nTotal Due: $1,971.00\n")
    doc_id = upload(client, resubmitted).json()["documents"][0]["id"]
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert "possible_duplicate" in {i["code"] for i in doc["validation"]}
    assert doc["queue"] == "exceptions"


def test_rules_crud_and_dry_run(client, samples):
    ids = upload_all(client, samples)
    rules = client.get("/api/rules").json()
    assert len(rules["rules"]) == 10 and "gt" in rules["operators"] and "fields.total" in rules["fields"]

    bad = client.post("/api/rules", json={"name": "x", "queue": "q", "conditions": []})
    assert bad.status_code == 422
    new = client.post("/api/rules", json={
        "name": "Contoso invoices to key accounts", "queue": "key-accounts", "priority": 25,
        "conditions": [{"field": "doc_type", "op": "eq", "value": "invoice"},
                       {"field": "fields.customer_name", "op": "contains", "value": "contoso"}]})
    assert new.status_code == 201
    rule = new.json()

    test = client.post("/api/rules/test", json={"document_id": ids["invoice_large_INV-3300.pdf"]}).json()
    assert test == {"queue": "key-accounts", "matched_rule": "Contoso invoices to key accounts", "matched": True}

    # Reprocessing applies the new rule.
    assert client.post(f"/api/documents/{ids['invoice_large_INV-3300.pdf']}/reprocess").status_code == 202
    assert client.get(f"/api/documents/{ids['invoice_large_INV-3300.pdf']}").json()["queue"] == "key-accounts"

    upd = client.put(f"/api/rules/{rule['id']}", json={**{k: rule[k] for k in ("name", "queue", "priority", "conditions")}, "enabled": False})
    assert upd.status_code == 200 and upd.json()["enabled"] is False
    test = client.post("/api/rules/test", json={"document_id": ids["invoice_large_INV-3300.pdf"]}).json()
    assert test["queue"] == "finance-approval"

    candidate = {"name": "c", "queue": "cand", "conditions": [{"field": "fields.total", "op": "lt", "value": 100}]}
    assert client.post("/api/rules/test", json={"document_id": ids["receipt_officemart.txt"], "rule": candidate}).json()["matched"] is False

    assert client.delete(f"/api/rules/{rule['id']}").status_code == 204
    assert client.delete(f"/api/rules/{rule['id']}").status_code == 404
    assert client.put("/api/rules/nope", json=candidate).status_code == 404


def test_exports(client, samples):
    ids = upload_all(client, samples)
    did = ids["invoice_acme_INV-2041.pdf"]
    j = client.get(f"/api/documents/{did}/export?format=json")
    assert j.status_code == 200 and j.json()["fields"]["invoice_number"] == "INV-2041"
    assert "attachment" in j.headers["content-disposition"]
    c = client.get(f"/api/documents/{did}/export?format=csv")
    rows = dict(csv.reader(io.StringIO(c.text)))
    assert rows["total"] == "1971.0" and rows["line_item_1"].startswith("Steel shelving units")
    assert client.get(f"/api/documents/{did}/export?format=xml").status_code == 422
    allcsv = list(csv.DictReader(io.StringIO(client.get("/api/export.csv").text)))
    assert len(allcsv) == 10
    assert {r["key_reference"] for r in allcsv} >= {"INV-2041", "PO-7781", "CLM-55821"}
    f = client.get(f"/api/documents/{did}/file")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")


def test_upload_rejections(client, tmp_path):
    exe = tmp_path / "virus.exe"
    exe.write_bytes(b"MZ...")
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    res = upload(client, exe, empty)
    assert res.status_code == 400
    reasons = {r["filename"]: r["reason"] for r in res.json()["rejected"]}
    assert "Unsupported" in reasons["virus.exe"] and "empty" in reasons["empty.txt"]


def test_upload_size_limit(client, settings, tmp_path):
    settings.max_upload_mb = 0  # every non-empty file is now too large
    big = tmp_path / "big.txt"
    big.write_text("invoice " * 10)
    assert upload(client, big).status_code == 400


def test_corrupt_pdf_marks_failed(client, tmp_path):
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"this is not a pdf")
    doc_id = upload(client, bad).json()["documents"][0]["id"]
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["status"] == "failed" and doc["error"]
    assert client.post(f"/api/documents/{doc_id}/approve", json={}).status_code == 409
    assert "processing_failed" in [a["action"] for a in client.get(f"/api/documents/{doc_id}/audit").json()]


def test_unknown_text_goes_to_general_inbox(client, tmp_path):
    memo = tmp_path / "memo.txt"
    memo.write_text("Team memo\nThe office will be closed on Friday for maintenance.")
    doc_id = upload(client, memo).json()["documents"][0]["id"]
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["doc_type"] == "other" and doc["queue"] == "manual-review"  # low confidence


def test_delete(client, samples):
    did = upload(client, samples / "receipt_officemart.txt").json()["documents"][0]["id"]
    assert client.delete(f"/api/documents/{did}").status_code == 204
    assert client.get(f"/api/documents/{did}").status_code == 404
    assert client.delete(f"/api/documents/{did}").status_code == 404
    assert any(a["action"] == "deleted" for a in client.get("/api/audit").json())


def test_api_key_protection(settings, samples):
    from fastapi.testclient import TestClient

    from documind.engines import RuleEngine
    from documind.main import create_app

    settings.api_key = "s3cret"
    app = create_app(settings, engine=RuleEngine())
    with TestClient(app) as c:
        assert c.get("/api/health").json()["auth_required"] is True
        assert c.get("/api/documents").status_code == 401
        assert c.get("/api/documents", headers={"X-API-Key": "wrong"}).status_code == 401
        assert c.get("/api/documents", headers={"X-API-Key": "s3cret"}).status_code == 200
        assert c.get("/").status_code == 200  # the web app shell itself is public
    app.state.db.close()


def test_persistence_across_restart(settings, samples):
    from fastapi.testclient import TestClient

    from documind.engines import RuleEngine
    from documind.main import create_app

    app = create_app(settings, engine=RuleEngine())
    with TestClient(app) as c:
        did = upload(c, samples / "contract_msa_v1.pdf").json()["documents"][0]["id"]
    app.state.db.close()
    app2 = create_app(settings, engine=RuleEngine())
    with TestClient(app2) as c:
        doc = c.get(f"/api/documents/{did}").json()
        assert doc["doc_type"] == "contract" and doc["fields"]["governing_law"] == "New York"
        assert len(c.get("/api/rules").json()["rules"]) == 10  # defaults not re-seeded
    app2.state.db.close()


def test_sample_loader(client, settings, samples, tmp_path):
    settings.samples_dir = tmp_path / "none"
    assert client.get("/api/samples").json() == []
    assert client.post("/api/samples/load").status_code == 404
    settings.samples_dir = samples
    names = client.get("/api/samples").json()
    assert "contract_msa_v1.pdf" in names and "scanned_invoice_INV-5120.png" in names
    res = client.post("/api/samples/load")
    assert res.status_code == 202 and len(res.json()["documents"]) == len(names)
    assert client.get("/api/documents").json()["total"] == len(names)
    statuses = {d["status"] for d in client.get("/api/documents").json()["documents"]}
    assert statuses <= {"processed", "needs_review"}
