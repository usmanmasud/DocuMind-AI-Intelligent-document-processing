import pytest

from documind.engines.rule_engine import RuleEngine, classify, detect_currency, parse_amount, parse_date
from documind.text_extract import UnsupportedFileError, extract_text


@pytest.mark.parametrize("text,expected", [
    ("Invoice Date: 2026-03-04", "2026-03-04"),
    ("Date: 03/04/2026", "2026-03-04"),
    ("Date: 25/12/2026", "2026-12-25"),
    ("on March 3, 2026 we", "2026-03-03"),
    ("on 3rd March 2026", "2026-03-03"),
    ("Sept 9, 2026", "2026-09-09"),
    ("the 1st day of June, 2026", "2026-06-01"),
    ("no date here", None),
    ("13/13/2026", None),
])
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("Total: $1,971.00", 1971.0),
    ("Total Due: 1,971.00 USD", 1971.0),
    ("Tax (8%): $146.00", 146.0),
    ("Balance: (250.00)", -250.0),
    ("EUR 12.5", 12.5),
    ("nothing", None),
])
def test_parse_amount(text, expected):
    assert parse_amount(text) == expected


def test_detect_currency():
    assert detect_currency("Total 10 EUR") == "EUR"
    assert detect_currency("£5.00") == "GBP"
    assert detect_currency("₦5,000") == "NGN"
    assert detect_currency("plain 5") is None


EXPECTED = {
    "invoice_acme_INV-2041.pdf": ("invoice", {
        "invoice_number": "INV-2041", "issue_date": "2026-03-03", "due_date": "2026-04-02",
        "vendor_name": "Acme Industrial Supplies LLC", "customer_name": "Northwind Insurance Group",
        "po_number": "PO-7781", "currency": "USD", "subtotal": 1825.0, "tax": 146.0, "total": 1971.0}),
    "purchase_order_PO-7781.pdf": ("purchase_order", {
        "po_number": "PO-7781", "order_date": "2026-02-20", "buyer_name": "Northwind Insurance Group",
        "supplier_name": "Acme Industrial Supplies LLC", "delivery_date": "2026-03-01", "total": 1825.0}),
    "contract_msa_v1.pdf": ("contract", {
        "title": "MASTER SERVICES AGREEMENT", "parties": ["Contoso Bank", "Fabrikam Software Inc"],
        "effective_date": "2026-01-15", "expiration_date": "2028-01-14", "governing_law": "New York",
        "contract_value": 480000.0, "termination_notice_days": 90.0, "auto_renewal": False, "signatures_present": True}),
    "contract_msa_v2.pdf": ("contract", {"governing_law": "Delaware", "auto_renewal": True, "termination_notice_days": 30.0}),
    "bank_statement_2026-10.pdf": ("bank_statement", {
        "bank_name": "First Meridian Bank", "account_holder": "Northwind Insurance Group", "account_number": "****9932",
        "period_start": "2026-10-01", "period_end": "2026-10-31", "opening_balance": 152340.10,
        "total_credits": 48900.0, "total_debits": 61215.35, "closing_balance": 140024.75}),
    "insurance_claim_CLM-55821.pdf": ("insurance_claim", {
        "claim_number": "CLM-55821", "policy_number": "POL-HOME-20931", "claimant_name": "Maria Okafor",
        "incident_date": "2026-11-28", "incident_type": "Water damage", "claim_amount": 38750.0}),
    "insurance_claim_CLM-60114.docx": ("insurance_claim", {"claim_number": "CLM-60114", "claim_amount": 4200.0, "claimant_name": "James Chen"}),
    "receipt_officemart.txt": ("receipt", {
        "merchant_name": "OfficeMart Store #212", "date": "2026-12-05", "tax": 9.92, "total": 133.87,
        "payment_method": "VISA ****4821"}),
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_samples_classified_and_extracted(samples, name):
    doc_type, fields = EXPECTED[name]
    text, pages = extract_text(samples / name)
    assert pages >= 1
    result = RuleEngine().analyze(text)
    assert result.doc_type == doc_type
    assert result.confidence >= 0.6
    for key, value in fields.items():
        assert result.fields[key] == value, key
    assert result.summary


def test_line_items_extracted(samples):
    result = RuleEngine().analyze(extract_text(samples / "invoice_acme_INV-2041.pdf")[0])
    assert [i["amount"] for i in result.fields["line_items"]] == [1000.0, 185.0, 640.0]
    assert result.fields["line_items"][1] == {"description": "Safety gloves (box)", "quantity": 10.0, "unit_price": 18.5, "amount": 185.0}


def test_unclassifiable_text_is_other():
    doc_type, conf, _ = classify("Hello team, lunch is at noon on Friday.")
    assert doc_type == "other" and conf < 0.5


def test_empty_text_returns_note():
    result = RuleEngine().analyze("   ")
    assert result.doc_type == "other"
    assert result.notes and "Tesseract" in result.notes[0]


def test_unsupported_extension(tmp_path):
    p = tmp_path / "x.exe"
    p.write_bytes(b"MZ")
    with pytest.raises(UnsupportedFileError):
        extract_text(p)
