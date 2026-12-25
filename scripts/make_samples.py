"""Generate realistic sample business documents into ./samples (PDF, DOCX and TXT).

Usage: python scripts/make_samples.py [output_dir]
"""

from __future__ import annotations

import sys
from pathlib import Path

from fpdf import FPDF

SAMPLES: dict[str, list[str]] = {
    "invoice_acme_INV-2041.pdf": [
        "# INVOICE",
        "Acme Industrial Supplies LLC",
        "450 Harbor Way, Oakland, CA 94607",
        "",
        "Invoice Number: INV-2041",
        "Invoice Date: March 3, 2026",
        "Due Date: April 2, 2026",
        "PO Number: PO-7781",
        "Bill To: Northwind Insurance Group",
        "",
        "Description  Qty  Unit Price  Amount",
        "Steel shelving units 4 250.00 1,000.00",
        "Safety gloves (box) 10 18.50 185.00",
        "Forklift maintenance 1 640.00 640.00",
        "",
        "Subtotal: $1,825.00",
        "Tax (8%): $146.00",
        "Total Due: $1,971.00 USD",
        "",
        "Payment terms: Net 30. Please remit to Acme Industrial Supplies LLC.",
    ],
    "invoice_bad_math_INV-9001.pdf": [
        "# INVOICE",
        "Globex Consulting Ltd",
        "",
        "Invoice Number: INV-9001",
        "Invoice Date: 2026-02-10",
        "Due Date: 2026-01-15",
        "Bill To: Contoso Bank",
        "",
        "Advisory services 10 150.00 1,500.00",
        "Travel expenses 1 320.00 300.00",
        "",
        "Subtotal: $1,800.00",
        "Tax: $144.00",
        "Total Due: $2,100.00",
    ],
    "invoice_large_INV-3300.pdf": [
        "# INVOICE",
        "Initech Data Centers Inc",
        "",
        "Invoice Number: INV-3300",
        "Invoice Date: 2026-11-20",
        "Due Date: 2026-12-20",
        "PO Number: PO-1200",
        "Bill To: Contoso Bank",
        "",
        "Server rack lease 12 2,000.00 24,000.00",
        "",
        "Subtotal: $24,000.00",
        "Tax: $0.00",
        "Total Due: $24,000.00",
    ],
    "purchase_order_PO-7781.pdf": [
        "# PURCHASE ORDER",
        "PO Number: PO-7781",
        "Order Date: February 20, 2026",
        "Buyer: Northwind Insurance Group",
        "Supplier: Acme Industrial Supplies LLC",
        "Delivery Date: March 1, 2026",
        "",
        "Steel shelving units 4 250.00 1,000.00",
        "Safety gloves (box) 10 18.50 185.00",
        "Forklift maintenance 1 640.00 640.00",
        "",
        "Total: $1,825.00 USD",
    ],
    "contract_msa_v1.pdf": [
        "# MASTER SERVICES AGREEMENT",
        "",
        "This Master Services Agreement (the \"Agreement\") is entered into as of January 15, 2026 "
        "by and between Contoso Bank, a Delaware corporation (\"Client\"), and Fabrikam Software Inc., "
        "a California corporation (\"Provider\").",
        "",
        "1. Term. This Agreement commences on the Effective Date and shall expire on January 14, 2028.",
        "Effective Date: January 15, 2026",
        "Expiration Date: January 14, 2028",
        "",
        "2. Fees. Client shall pay Provider a total fee of $480,000.00 USD, payable quarterly in advance. "
        "Invoices are due within 30 days of receipt.",
        "",
        "3. Termination. Either party may terminate this Agreement for convenience upon ninety (90) days' "
        "prior written notice to the other party.",
        "",
        "4. Confidentiality. Each party shall keep the other party's Confidential Information confidential.",
        "",
        "5. Governing Law. This Agreement shall be governed by the laws of the State of New York, without "
        "regard to its conflict of laws principles.",
        "",
        "IN WITNESS WHEREOF, the parties have executed this Agreement as of the Effective Date.",
        "Signature: ______________________  Contoso Bank",
        "Signature: ______________________  Fabrikam Software Inc.",
    ],
    "contract_msa_v2.pdf": [
        "# MASTER SERVICES AGREEMENT",
        "",
        "This Master Services Agreement (the \"Agreement\") is entered into as of January 15, 2026 "
        "by and between Contoso Bank, a Delaware corporation (\"Client\"), and Fabrikam Software Inc., "
        "a California corporation (\"Provider\").",
        "",
        "1. Term. This Agreement commences on the Effective Date and shall expire on January 14, 2029.",
        "Effective Date: January 15, 2026",
        "Expiration Date: January 14, 2029",
        "",
        "2. Fees. Client shall pay Provider a total fee of $525,000.00 USD, payable quarterly in advance. "
        "Invoices are due within 45 days of receipt.",
        "",
        "3. Termination. Either party may terminate this Agreement for convenience upon thirty (30) days' "
        "prior written notice to the other party. This Agreement shall automatically renew for successive "
        "one-year terms.",
        "",
        "4. Confidentiality. Each party shall keep the other party's Confidential Information confidential.",
        "",
        "5. Governing Law. This Agreement shall be governed by the laws of the State of Delaware, without "
        "regard to its conflict of laws principles.",
        "",
        "IN WITNESS WHEREOF, the parties have executed this Agreement as of the Effective Date.",
        "Signature: ______________________  Contoso Bank",
        "Signature: ______________________  Fabrikam Software Inc.",
    ],
    "bank_statement_2026-10.pdf": [
        "# First Meridian Bank",
        "ACCOUNT STATEMENT",
        "Account Holder: Northwind Insurance Group",
        "Account Number: 0012-4471-9932",
        "Statement Period: October 1, 2026 to October 31, 2026",
        "",
        "Opening Balance: $152,340.10",
        "Total Credits: $48,900.00",
        "Total Debits: $61,215.35",
        "Closing Balance: $140,024.75",
        "",
        "Date  Description  Amount",
        "10/03/2026 Deposit - premium receipts 48,900.00",
        "10/15/2026 Withdrawal - payroll 61,215.35",
    ],
    "insurance_claim_CLM-55821.pdf": [
        "# PROPERTY INSURANCE CLAIM FORM",
        "Claim Number: CLM-55821",
        "Policy Number: POL-HOME-20931",
        "Claimant Name: Maria Okafor",
        "Date of Loss: November 28, 2026",
        "Type of Loss: Water damage",
        "Claim Amount: $38,750.00",
        "Description: Burst pipe in upstairs bathroom flooded kitchen and living room ceilings.",
        "",
        "I certify that the information provided is true. Insured signature on file.",
    ],
    "receipt_officemart.txt": [
        "OfficeMart Store #212",
        "SALES RECEIPT",
        "Date: 12/05/2026",
        "Cashier: Dana",
        "Printer paper 5 8.99 44.95",
        "Toner cartridge 1 79.00 79.00",
        "Subtotal: $123.95",
        "Tax: $9.92",
        "Total: $133.87",
        "Paid with: VISA ****4821",
        "Thank you for your purchase!",
    ],
}


def _pdf(lines: list[str], path: Path) -> None:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    for line in lines:
        if line.startswith("# "):
            pdf.set_font("Helvetica", "B", 16)
            pdf.cell(0, 10, line[2:], new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", size=11)
        elif not line:
            pdf.ln(4)
        else:
            pdf.set_font("Helvetica", size=11)
            pdf.multi_cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(path))


def _docx(lines: list[str], path: Path) -> None:
    import docx

    document = docx.Document()
    for line in lines:
        if line.startswith("# "):
            document.add_heading(line[2:], level=1)
        else:
            document.add_paragraph(line)
    document.save(str(path))


SCANNED_INVOICE = [
    "INVOICE",
    "Umbrella Office Furniture Ltd",
    "",
    "Invoice Number: INV-5120",
    "Invoice Date: 2026-11-02",
    "Due Date: 2026-12-02",
    "PO Number: PO-3310",
    "Bill To: Contoso Bank",
    "",
    "Ergonomic chairs 6 310.00 1,860.00",
    "Standing desks 2 540.00 1,080.00",
    "",
    "Subtotal: $2,940.00",
    "Tax: $235.20",
    "Total Due: $3,175.20",
]

SCANNED_CLAIM = [
    "AUTO INSURANCE CLAIM FORM",
    "Claim Number: CLM-70442",
    "Policy Number: POL-AUTO-55190",
    "Claimant Name: Aisha Bello",
    "Date of Loss: 2026-12-10",
    "Type of Loss: Collision",
    "Claim Amount: $6,400.00",
    "Description: Rear bumper and tail lights damaged at a junction.",
]


def _scan_image(lines: list[str]):
    """Render lines as a greyscale 'scanned page' image with no text layer."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    font = ImageFont.load_default(size=34)
    title = ImageFont.load_default(size=46)
    img = Image.new("L", (1700, 120 + 58 * len(lines)), 246)
    draw = ImageDraw.Draw(img)
    y = 70
    for i, line in enumerate(lines):
        draw.text((110, y), line, fill=25, font=title if i == 0 else font)
        y += 58
    # A slight blur and tilt make it look (and OCR) like a real scan.
    return img.rotate(0.4, fillcolor=246, expand=False).filter(ImageFilter.GaussianBlur(0.6))


def generate(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, lines in SAMPLES.items():
        path = out / name
        if name.endswith(".pdf"):
            _pdf(lines, path)
        else:
            path.write_text("\n".join(lines), encoding="utf-8")
        written.append(path)
    # A DOCX copy of the claim, to exercise Word extraction.
    docx_path = out / "insurance_claim_CLM-60114.docx"
    claim = [l.replace("CLM-55821", "CLM-60114").replace("38,750.00", "4,200.00").replace("Water damage", "Theft")
              .replace("Maria Okafor", "James Chen").replace("November 28, 2026", "December 1, 2026")
              .replace("Burst pipe in upstairs bathroom flooded kitchen and living room ceilings.", "Laptop and camera stolen from vehicle.")
             for l in SAMPLES["insurance_claim_CLM-55821.pdf"]]
    _docx(claim, docx_path)
    written.append(docx_path)
    # Scans: an image, and a PDF that contains only an image (no text layer). Both need OCR.
    png = out / "scanned_invoice_INV-5120.png"
    _scan_image(SCANNED_INVOICE).save(png)
    scanned_pdf = out / "scanned_claim_CLM-70442.pdf"
    _scan_image(SCANNED_CLAIM).convert("RGB").save(scanned_pdf, "PDF", resolution=200)
    written += [png, scanned_pdf]
    return written


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "samples"
    for p in generate(target):
        print(p)
