from datetime import date

from documind.compare import compare_documents, invoice_po_match
from documind.routing import DEFAULT_RULES, condition_matches, route, validate_rule
from documind.validation import validate, validation_status

TODAY = date(2026, 6, 1)


def codes(issues):
    return {i["code"] for i in issues}


def test_clean_invoice_passes():
    fields = {"invoice_number": "1", "issue_date": "2026-05-01", "due_date": "2026-06-30", "vendor_name": "V",
              "po_number": "PO-1", "subtotal": 100.0, "tax": 10.0, "total": 110.0,
              "line_items": [{"description": "a", "quantity": 2, "unit_price": 50, "amount": 100}]}
    issues = validate("invoice", fields, today=TODAY)
    assert issues == []
    assert validation_status(issues) == "passed"


def test_invoice_errors_detected():
    fields = {"invoice_number": "1", "issue_date": "2026-05-01", "due_date": "2026-04-01", "vendor_name": "V",
              "subtotal": 100.0, "tax": 10.0, "total": 120.0,
              "line_items": [{"description": "a", "quantity": 2, "unit_price": 50, "amount": 90}]}
    c = codes(validate("invoice", fields, today=TODAY))
    assert {"total_mismatch", "line_item_math", "line_items_sum", "due_before_issue", "overdue", "no_po"} <= c


def test_missing_required_and_low_confidence():
    issues = validate("invoice", {"vendor_name": "V", "invoice_number": "X"}, {"vendor_name": 0.5})
    c = codes(issues)
    assert "missing_required" in c and "low_confidence" in c
    assert validation_status(issues) == "failed"


def test_bank_statement_balance():
    ok = {"bank_name": "B", "account_holder": "H", "period_start": "2026-01-01", "period_end": "2026-01-31",
          "opening_balance": 100.0, "total_credits": 50.0, "total_debits": 30.0, "closing_balance": 120.0}
    assert validate("bank_statement", ok, today=TODAY) == []
    bad = dict(ok, closing_balance=999.0)
    assert "balance_mismatch" in codes(validate("bank_statement", bad, today=TODAY))


def test_contract_checks():
    f = {"title": "T", "parties": ["A"], "effective_date": "2026-01-01", "expiration_date": "2026-06-20",
         "signatures_present": False, "auto_renewal": True}
    c = codes(validate("contract", f, today=TODAY))
    assert {"expiring_soon", "single_party", "no_signatures", "auto_renewal", "no_governing_law"} <= c
    f2 = dict(f, expiration_date="2025-01-01")
    assert "expires_before_effective" in codes(validate("contract", f2, today=TODAY))


def test_claim_checks():
    f = {"claim_number": "C", "policy_number": "P", "claimant_name": "N", "incident_date": "2027-01-01", "claim_amount": 5.0}
    assert "future_incident" in codes(validate("insurance_claim", f, today=TODAY))
    f2 = dict(f, incident_date="2024-01-01")
    assert "late_claim" in codes(validate("insurance_claim", f2, today=TODAY))


def test_invalid_types():
    c = codes(validate("receipt", {"merchant_name": "M", "date": "not-a-date", "total": "abc"}))
    assert {"invalid_date", "invalid_number"} <= c


def test_condition_operators():
    ctx = {"doc_type": "invoice", "confidence": 0.8, "fields": {"total": 500.0, "parties": ["Acme Inc"], "po": None}}
    assert condition_matches(ctx, {"field": "doc_type", "op": "eq", "value": "INVOICE"})
    assert condition_matches(ctx, {"field": "doc_type", "op": "neq", "value": "contract"})
    assert condition_matches(ctx, {"field": "fields.total", "op": "gt", "value": "400"})
    assert not condition_matches(ctx, {"field": "fields.total", "op": "lt", "value": 400})
    assert condition_matches(ctx, {"field": "fields.total", "op": "gte", "value": 500})
    assert condition_matches(ctx, {"field": "fields.parties", "op": "contains", "value": "acme"})
    assert condition_matches(ctx, {"field": "fields.po", "op": "missing"})
    assert condition_matches(ctx, {"field": "fields.total", "op": "exists"})
    assert condition_matches(ctx, {"field": "doc_type", "op": "in", "value": "receipt, invoice"})
    assert not condition_matches(ctx, {"field": "fields.nope", "op": "eq", "value": "x"})


def test_default_routing():
    base = {"confidence": 0.9, "validation_status": "passed"}
    assert route({**base, "doc_type": "invoice", "fields": {"total": 50}}, DEFAULT_RULES)[0] == "accounts-payable"
    assert route({**base, "doc_type": "invoice", "fields": {"total": 50000}}, DEFAULT_RULES)[0] == "finance-approval"
    assert route({**base, "doc_type": "invoice", "validation_status": "failed", "fields": {}}, DEFAULT_RULES)[0] == "exceptions"
    assert route({**base, "doc_type": "contract", "confidence": 0.3, "fields": {}}, DEFAULT_RULES)[0] == "manual-review"
    assert route({**base, "doc_type": "other", "fields": {}}, DEFAULT_RULES) == ("general-inbox", None)
    disabled = [dict(r, enabled=False) if r["queue"] == "legal-review" else r for r in DEFAULT_RULES]
    assert route({**base, "doc_type": "contract", "fields": {}}, disabled)[0] == "general-inbox"


def test_validate_rule():
    assert validate_rule({"name": "", "queue": "", "conditions": []}) == [
        "name is required", "queue is required", "at least one condition is required"]
    assert validate_rule({"name": "a", "queue": "q", "conditions": [{"field": "x", "op": "bogus"}]})


def test_invoice_po_match():
    inv = {"po_number": "PO-1", "vendor_name": "Acme Industrial Supplies LLC", "subtotal": 100.0}
    po = {"po_number": "po-1", "supplier_name": "Acme Industrial Supplies", "total": 100.0}
    assert invoice_po_match(inv, po)["overall"] == "pass"
    assert invoice_po_match(dict(inv, subtotal=150.0), po)["overall"] == "fail"
    assert invoice_po_match({"vendor_name": "ACME Industrial Supplies, Inc."}, po)["overall"] == "partial"  # no PO number / amount
    assert invoice_po_match({"vendor_name": "Acme"}, po)["overall"] == "fail"  # different vendor name


def test_compare_documents_field_diffs():
    a = {"id": "a", "doc_type": "contract", "fields": {"governing_law": "New York", "title": "MSA"}, "text": "x\ny"}
    b = {"id": "b", "doc_type": "contract", "fields": {"governing_law": "Delaware", "title": "MSA"}, "text": "x\nz"}
    r = compare_documents(a, b)
    statuses = {d["field"]: d["status"] for d in r["field_diffs"]}
    assert statuses == {"governing_law": "changed", "title": "same"}
    assert r["lines_added"] == 1 and r["lines_removed"] == 1
    assert 0 < r["text_similarity"] < 1
