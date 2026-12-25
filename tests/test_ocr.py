"""OCR tests. The real-Tesseract tests run wherever Tesseract is installed (e.g. the Docker image)."""

from __future__ import annotations

import pytest

from conftest import upload
from documind import ocr, pipeline

real_ocr = pytest.mark.skipif(not ocr.ocr_available(), reason="Tesseract is not installed")


def test_needs_ocr():
    assert ocr.needs_ocr("", 1)
    assert ocr.needs_ocr("  \n ", 3)
    assert not ocr.needs_ocr("Invoice Number: INV-1 Total: 100.00", 1)


def test_scan_without_ocr_is_flagged(client, samples, monkeypatch):
    monkeypatch.setattr(pipeline, "ocr_available", lambda: False)
    doc_id = upload(client, samples / "scanned_invoice_INV-5120.png").json()["documents"][0]["id"]
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["doc_type"] == "other" and doc["queue"] == "manual-review" and doc["status"] == "needs_review"
    assert any("Tesseract" in n for n in doc["notes"])


def test_scan_with_ocr_is_processed(client, samples, monkeypatch):
    """Pipeline behaviour with OCR, using a stand-in for Tesseract so it runs everywhere."""
    fake_text = ("INVOICE\nUmbrella Office Furniture Ltd\nInvoice Number: INV-5120\nInvoice Date: 2026-11-02\n"
                 "Due Date: 2026-12-02\nPO Number: PO-3310\nBill To: Contoso Bank\nSubtotal: $2,940.00\n"
                 "Tax: $235.20\nTotal Due: $3,175.20\n")
    monkeypatch.setattr(pipeline, "ocr_available", lambda: True)
    monkeypatch.setattr(pipeline, "ocr_file", lambda path: (fake_text, 1))
    doc_id = upload(client, samples / "scanned_claim_CLM-70442.pdf").json()["documents"][0]["id"]
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["engine"] == "rules+ocr"
    assert doc["doc_type"] == "invoice" and doc["fields"]["invoice_number"] == "INV-5120"
    assert doc["text"].startswith("INVOICE")
    assert pipeline.OCR_NOTE in doc["notes"]
    assert not any("No machine-readable text" in n for n in doc["notes"])


def test_ocr_failure_is_reported(client, samples, monkeypatch):
    def boom(path):
        raise ocr.OCRError("OCR failed: broken image")

    monkeypatch.setattr(pipeline, "ocr_available", lambda: True)
    monkeypatch.setattr(pipeline, "ocr_file", boom)
    doc_id = upload(client, samples / "scanned_invoice_INV-5120.png").json()["documents"][0]["id"]
    doc = client.get(f"/api/documents/{doc_id}").json()
    assert doc["status"] == "needs_review" and "OCR failed: broken image" in doc["notes"]


def test_text_pdfs_skip_ocr(client, samples, monkeypatch):
    called = []
    monkeypatch.setattr(pipeline, "ocr_available", lambda: True)
    monkeypatch.setattr(pipeline, "ocr_file", lambda p: called.append(p) or ("", 1))
    upload(client, samples / "invoice_acme_INV-2041.pdf")
    assert called == []


@real_ocr
def test_real_ocr_scanned_invoice_image(samples):
    text, pages = ocr.ocr_file(samples / "scanned_invoice_INV-5120.png")
    assert pages == 1 and "INV-5120" in text


@real_ocr
def test_real_ocr_end_to_end(client, samples):
    ids = {}
    for name in ("scanned_invoice_INV-5120.png", "scanned_claim_CLM-70442.pdf"):
        ids[name] = upload(client, samples / name).json()["documents"][0]["id"]

    inv = client.get(f"/api/documents/{ids['scanned_invoice_INV-5120.png']}").json()
    assert inv["engine"] == "rules+ocr" and inv["doc_type"] == "invoice"
    f = inv["fields"]
    assert f["invoice_number"] == "INV-5120"
    assert f["issue_date"] == "2026-11-02" and f["due_date"] == "2026-12-02"
    assert f["po_number"] == "PO-3310" and f["customer_name"] == "Contoso Bank"
    assert (f["subtotal"], f["tax"], f["total"]) == (2940.0, 235.2, 3175.2)
    assert inv["queue"] == "accounts-payable", inv["validation"]

    claim = client.get(f"/api/documents/{ids['scanned_claim_CLM-70442.pdf']}").json()
    assert claim["engine"] == "rules+ocr" and claim["doc_type"] == "insurance_claim"
    c = claim["fields"]
    assert c["claim_number"] == "CLM-70442" and c["policy_number"] == "POL-AUTO-55190"
    assert c["claimant_name"] == "Aisha Bello" and c["claim_amount"] == 6400.0
    assert c["incident_date"] == "2026-12-10"
    assert claim["queue"] == "claims-processing"
