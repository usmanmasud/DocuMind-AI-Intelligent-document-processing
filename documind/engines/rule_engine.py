"""Offline, deterministic extraction engine based on keywords and patterns.

Used when no Claude credentials are configured, and as a fallback when a Claude
call fails. It handles cleanly laid-out digital documents well; scanned images
are read with OCR (Tesseract) first; unusual layouts may need manual correction.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..schemas import DOC_TYPES
from .base import Analysis

# ---------------------------------------------------------------- classification

KEYWORDS: dict[str, list[tuple[str, float]]] = {
    "invoice": [
        (r"\binvoice\b", 3), (r"\binvoice\s*(no|number|#)", 3), (r"\bbill\s*to\b", 2),
        (r"\bamount\s*due\b", 2), (r"\bdue\s*date\b", 1.5), (r"\bsubtotal\b", 1), (r"\bremit\b", 1),
    ],
    "receipt": [
        (r"\breceipt\b", 3), (r"\bthank you for your (purchase|business)\b", 2), (r"\bcashier\b", 2),
        (r"\bchange\s*due\b", 2), (r"\bpaid\s*(by|with)\b", 1.5), (r"\b(visa|mastercard|amex)\b", 1),
    ],
    "purchase_order": [
        (r"\bpurchase\s*order\b", 4), (r"\bp\.?o\.?\s*(no|number|#)", 2), (r"\bship\s*to\b", 1),
        (r"\bsupplier\b", 1.5), (r"\bdelivery\s*date\b", 1.5), (r"\bbuyer\b", 1),
    ],
    "contract": [
        (r"\bagreement\b", 3), (r"\bhereinafter\b", 2), (r"\bwhereas\b", 2), (r"\bgoverning\s*law\b", 2),
        (r"\bin witness whereof\b", 2), (r"\bterminat(e|ion)\b", 1), (r"\bparties\b", 1.5),
        (r"\bindemnif", 1.5), (r"\bconfidential", 1),
    ],
    "bank_statement": [
        (r"\b(bank|account)\s*statement\b", 4), (r"\bopening\s*balance\b", 2.5), (r"\bclosing\s*balance\b", 2.5),
        (r"\bstatement\s*period\b", 2), (r"\bwithdrawal", 1), (r"\bdeposit", 1),
    ],
    "insurance_claim": [
        (r"\bclaim\s*(no|number|#|form)\b", 3), (r"\bpolicy\s*(no|number|#)", 2.5), (r"\bclaimant\b", 3),
        (r"\bdate\s*of\s*(loss|incident)\b", 2), (r"\binsur(ed|er|ance)\b", 1.5),
    ],
}


def classify(text: str) -> tuple[str, float, dict[str, float]]:
    lowered = text.lower()
    head = lowered[:400]
    scores: dict[str, float] = {}
    for doc_type, patterns in KEYWORDS.items():
        score = 0.0
        for pattern, weight in patterns:
            hits = len(re.findall(pattern, lowered))
            if hits:
                score += weight * min(hits, 3) ** 0.5
                if re.search(pattern, head):
                    score += weight * 0.5  # titles carry extra signal
        scores[doc_type] = round(score, 2)
    best = max(scores, key=lambda k: scores[k]) if scores else "other"
    total = sum(scores.values())
    if scores.get(best, 0) < 3:
        return "other", 0.3, scores
    confidence = min(0.97, 0.5 + 0.5 * scores[best] / total) if total else 0.3
    return best, round(confidence, 2), scores


# ---------------------------------------------------------------- value parsing

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9

_MONTH_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
DATE_PATTERNS = [
    re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"),
    re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b"),
    re.compile(rf"\b{_MONTH_RE}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I),
    re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?{_MONTH_RE}\.?,?\s+(\d{{4}})\b", re.I),
]


def parse_date(text: str) -> str | None:
    """Return the first date in text as ISO YYYY-MM-DD."""
    found = parse_date_pos(text)
    return found[1] if found else None


def parse_date_pos(text: str) -> tuple[int, str] | None:
    """Return (offset, iso_date) for the first date in text."""
    best: tuple[int, str] | None = None
    for idx, pattern in enumerate(DATE_PATTERNS):
        m = pattern.search(text)
        if not m:
            continue
        try:
            if idx == 0:
                y, mo, d = int(m[1]), int(m[2]), int(m[3])
            elif idx == 1:
                a, b, y = int(m[1]), int(m[2]), int(m[3])
                mo, d = (a, b) if a <= 12 else (b, a)  # US order unless impossible
            elif idx == 2:
                mo, d, y = MONTHS[m[1].lower()[:3]], int(m[2]), int(m[3])
            else:
                d, mo, y = int(m[1]), MONTHS[m[2].lower()[:3]], int(m[3])
            iso = date(y, mo, d).isoformat()
        except (ValueError, KeyError):
            continue
        if best is None or m.start() < best[0]:
            best = (m.start(), iso)
    return best


AMOUNT_RE = re.compile(r"(?<![\w.])(?:[$€£₦]|USD|EUR|GBP|NGN|CAD|AUD)?\s?-?\(?\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?\)?(?![\d%])|(?<![\w.])-?\d+(?:\.\d{1,2})?(?![\d%])")


def parse_amount(text: str) -> float | None:
    """Return the last monetary amount on a line (labels come first, values last)."""
    candidates = []
    for m in AMOUNT_RE.finditer(text):
        raw = m.group(0)
        digits = re.sub(r"[^\d.\-]", "", raw)
        if not digits or digits in {"-", "."}:
            continue
        try:
            value = float(digits)
        except ValueError:
            continue
        negative = "(" in raw and ")" in raw
        candidates.append(-abs(value) if negative else value)
    return candidates[-1] if candidates else None


CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₦": "NGN"}


def detect_currency(text: str) -> str | None:
    m = re.search(r"\b(USD|EUR|GBP|NGN|CAD|AUD|JPY|CHF|INR|ZAR|KES)\b", text)
    if m:
        return m.group(1)
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in text:
            return code
    return None


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def find_labeled(text: str, labels: list[str], *, same_line_only: bool = False) -> str | None:
    """Find the value after one of the labels, e.g. 'Invoice Number: INV-001'."""
    lines = _lines(text)
    for label in labels:
        rx = re.compile(rf"^{label}\b\s*[:#.\-]?\s*(.*)$", re.I)
        for i, line in enumerate(lines):
            m = rx.match(line)
            if not m:
                continue
            value = m.group(1).strip(" :#-\t")
            if value:
                return value
            if not same_line_only and i + 1 < len(lines):
                return lines[i + 1]
    return None


def _labeled_amount(text: str, labels: list[str]) -> float | None:
    for label in labels:
        rx = re.compile(rf"\b{label}\b[^\n\d$€£₦\-(]*([^\n]*)", re.I)
        for m in rx.finditer(text):
            value = parse_amount(m.group(1))
            if value is not None:
                return value
    return None


def _labeled_date(text: str, labels: list[str], max_gap: int = 12) -> str | None:
    """Find a date that directly follows one of the labels (within max_gap characters)."""
    for label in labels:
        rx = re.compile(rf"\b{label}\b\s*[:\-]?\s*([^\n]*)", re.I)
        for m in rx.finditer(text):
            found = parse_date_pos(m.group(1)[:60])
            if found and found[0] <= max_gap:
                return found[1]
    return None


def _clean_name(value: str | None) -> str | None:
    if not value:
        return None
    value = re.split(r"\s{3,}|\t", value)[0].strip(" ,.:;")
    return value[:120] or None


# ---------------------------------------------------------------- line items

LINE_ITEM_RE = re.compile(
    r"^(?P<desc>[A-Za-z][^\n]*?)\s+(?P<qty>\d+(?:\.\d+)?)\s+(?:x\s+)?[$€£₦]?\s?(?P<price>\d{1,3}(?:,\d{3})*(?:\.\d{2}))\s+[$€£₦]?\s?(?P<amount>\d{1,3}(?:,\d{3})*(?:\.\d{2}))$"
)


def extract_line_items(text: str) -> list[dict[str, Any]]:
    items = []
    for line in _lines(text):
        m = LINE_ITEM_RE.match(line)
        if not m:
            continue
        desc = m["desc"].strip()
        if re.match(r"(sub)?total|tax|vat|balance|amount", desc, re.I):
            continue
        items.append({
            "description": desc,
            "quantity": float(m["qty"]),
            "unit_price": float(m["price"].replace(",", "")),
            "amount": float(m["amount"].replace(",", "")),
        })
    return items


# ---------------------------------------------------------------- per-type extractors

def _invoice(text: str) -> dict[str, Any]:
    return {
        "invoice_number": _clean_name(find_labeled(text, [r"invoice\s*(?:no\.?|number|#)", r"inv\s*#"], same_line_only=True)),
        "issue_date": _labeled_date(text, [r"invoice\s*date", r"issue\s*date", r"date\s*of\s*issue", r"date"]),
        "due_date": _labeled_date(text, [r"due\s*date", r"payment\s*due", r"due\s*by"]),
        "vendor_name": _clean_name(find_labeled(text, [r"from", r"vendor", r"seller", r"supplier"])) or _first_line(text),
        "customer_name": _clean_name(find_labeled(text, [r"bill\s*to", r"billed\s*to", r"customer", r"client"])),
        "po_number": _clean_name(find_labeled(text, [r"p\.?o\.?\s*(?:no\.?|number|#)", r"purchase\s*order\s*(?:no\.?|number|#)?"], same_line_only=True)),
        "currency": detect_currency(text),
        "subtotal": _labeled_amount(text, [r"sub\s*-?total"]),
        "tax": _labeled_amount(text, [r"(?:sales\s*)?tax(?:\s*\([^)]*\))?", r"vat"]),
        "total": _labeled_amount(text, [r"total\s*due", r"amount\s*due", r"balance\s*due", r"grand\s*total", r"(?<!sub)(?<!sub-)(?<!sub )total"]),
        "line_items": extract_line_items(text) or None,
    }


def _receipt(text: str) -> dict[str, Any]:
    return {
        "merchant_name": _clean_name(find_labeled(text, [r"merchant", r"store"])) or _first_line(text),
        "date": _labeled_date(text, [r"date", r"transaction\s*date"]) or parse_date(text),
        "currency": detect_currency(text),
        "tax": _labeled_amount(text, [r"tax", r"vat"]),
        "total": _labeled_amount(text, [r"total\s*paid", r"amount\s*paid", r"grand\s*total", r"(?<!sub)total"]),
        "payment_method": _clean_name(find_labeled(text, [r"payment\s*method", r"paid\s*(?:by|with)", r"tender"], same_line_only=True)),
    }


def _purchase_order(text: str) -> dict[str, Any]:
    return {
        "po_number": _clean_name(find_labeled(text, [r"p\.?o\.?\s*(?:no\.?|number|#)", r"purchase\s*order\s*(?:no\.?|number|#)", r"order\s*(?:no\.?|number|#)"], same_line_only=True)),
        "order_date": _labeled_date(text, [r"order\s*date", r"po\s*date", r"date"]),
        "buyer_name": _clean_name(find_labeled(text, [r"buyer", r"bill\s*to", r"ordered\s*by"])),
        "supplier_name": _clean_name(find_labeled(text, [r"supplier", r"vendor", r"seller"])),
        "delivery_date": _labeled_date(text, [r"delivery\s*date", r"deliver\s*by", r"ship\s*date", r"required\s*by"]),
        "currency": detect_currency(text),
        "total": _labeled_amount(text, [r"total\s*amount", r"grand\s*total", r"(?<!sub)total"]),
        "line_items": extract_line_items(text) or None,
    }


def _parties(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text)
    m = re.search(
        r"\bbetween\s+(.+?)(?:\s*\([^)]*\))?,?\s+and\s+(.+?)(?:\s*\([^)]*\)|[.;]|,\s*(?:a|an|each|collectively|hereinafter)\b)",
        flat, re.I)
    parties: list[str] = []
    if m:
        for raw in (m.group(1), m.group(2)):
            name = re.split(r",\s*(?:a|an)\s", raw)[0]
            name = re.sub(r"^(?:by\s+and\s+between\s+|the\s+)", "", name, flags=re.I).strip(" ,.\"'")
            if name:
                parties.append(name[:120])
    for label in [r"party\s*a", r"party\s*b", r"client", r"provider", r"contractor", r"licensor", r"licensee"]:
        value = find_labeled(text, [label], same_line_only=True)
        if value and len(value) < 120 and value not in parties and not parties:
            parties.append(_clean_name(value) or value)
    return parties


def _contract(text: str) -> dict[str, Any]:
    flat = re.sub(r"\s+", " ", text)
    title = None
    for line in _lines(text)[:5]:
        if re.search(r"agreement|contract", line, re.I):
            title = line.strip()[:150]
            break
    law = re.search(r"governed by (?:and construed in accordance with )?the laws? of (?:the )?(?:state of |commonwealth of )?([A-Z][A-Za-z ]+?)(?=[,.;]| without| and\b)", flat)
    notice = re.search(r"(\d+|thirty|sixty|ninety|fifteen)\s*(?:\(\d+\)\s*)?days'?\s*(?:prior\s*)?(?:written\s*)?notice", flat, re.I)
    words = {"fifteen": 15, "thirty": 30, "sixty": 60, "ninety": 90}
    notice_days = None
    if notice:
        token = notice.group(1).lower()
        notice_days = float(words.get(token, token)) if token in words or token.isdigit() else None
    value = _labeled_amount(text, [r"contract\s*value", r"total\s*(?:contract\s*)?(?:value|fee|price|consideration)", r"(?:annual|total)\s*fees?"])
    if value is None:
        m = re.search(r"(?:fee|sum|amount|price)\s+of\s+([$€£₦]\s?[\d,]+(?:\.\d{2})?|(?:USD|EUR|GBP)\s?[\d,]+(?:\.\d{2})?)", flat, re.I)
        value = parse_amount(m.group(1)) if m else None
    payment = [m.group(1).strip() for m in re.finditer(
        r"(net\s*\d+|(?:due\s+)?within\s+\d+\s+days\s+of\s+(?:receipt|invoice)|payable\s+(?:monthly|quarterly|annually)(?:\s+in\s+(?:advance|arrears))?)", flat, re.I)]
    return {
        "title": title,
        "parties": _parties(text) or None,
        "effective_date": _labeled_date(text, [r"effective\s*date", r"effective\s*as\s*of", r"dated\s*as\s*of", r"entered\s*into\s*(?:on|as\s*of)", r"commenc\w*\s*on"]),
        "expiration_date": _labeled_date(text, [r"expiration\s*date", r"expir\w*\s*on", r"terminat\w*\s*on", r"end\s*date", r"until"]),
        "governing_law": re.sub(r"^(?:the\s+)?(?:state|commonwealth|province)\s+of\s+", "", law.group(1).strip(), flags=re.I) if law else None,
        "contract_value": value,
        "currency": detect_currency(text),
        "payment_terms": "; ".join(dict.fromkeys(payment))[:200] or None,
        "termination_notice_days": notice_days,
        "auto_renewal": bool(re.search(r"automatic(?:ally)?\s*renew", flat, re.I)),
        "signatures_present": bool(re.search(r"in witness whereof|signature\s*:|signed\s*by|^\s*by\s*:\s*_+", text, re.I | re.M)),
    }


def _bank_statement(text: str) -> dict[str, Any]:
    acct = find_labeled(text, [r"account\s*(?:no\.?|number|#)"], same_line_only=True)
    masked = None
    if acct:
        digits = re.sub(r"\D", "", acct)
        masked = f"****{digits[-4:]}" if len(digits) >= 4 else acct
    period = re.search(r"(?:statement\s*)?period\s*:?\s*([^\n]+)", text, re.I)
    start = end = None
    if period:
        dates = re.split(r"\s+(?:to|through|-|–)\s+", period.group(1), maxsplit=1)
        start = parse_date(dates[0])
        end = parse_date(dates[1]) if len(dates) > 1 else None
    return {
        "bank_name": _clean_name(find_labeled(text, [r"bank\s*name", r"bank"], same_line_only=True)) or _first_line(text),
        "account_holder": _clean_name(find_labeled(text, [r"account\s*holder", r"account\s*name", r"customer\s*name", r"name"], same_line_only=True)),
        "account_number": masked,
        "period_start": start or _labeled_date(text, [r"from", r"period\s*start"]),
        "period_end": end or _labeled_date(text, [r"to", r"period\s*end"]),
        "currency": detect_currency(text),
        "opening_balance": _labeled_amount(text, [r"opening\s*balance", r"beginning\s*balance", r"previous\s*balance"]),
        "total_credits": _labeled_amount(text, [r"total\s*(?:credits|deposits)"]),
        "total_debits": _labeled_amount(text, [r"total\s*(?:debits|withdrawals)"]),
        "closing_balance": _labeled_amount(text, [r"closing\s*balance", r"ending\s*balance", r"new\s*balance"]),
    }


def _insurance_claim(text: str) -> dict[str, Any]:
    return {
        "claim_number": _clean_name(find_labeled(text, [r"claim\s*(?:no\.?|number|#)"], same_line_only=True)),
        "policy_number": _clean_name(find_labeled(text, [r"policy\s*(?:no\.?|number|#)"], same_line_only=True)),
        "claimant_name": _clean_name(find_labeled(text, [r"claimant(?:\s*name)?", r"insured(?:\s*name)?", r"policy\s*holder"], same_line_only=True)),
        "incident_date": _labeled_date(text, [r"date\s*of\s*(?:loss|incident|accident)", r"incident\s*date", r"loss\s*date"]),
        "incident_type": _clean_name(find_labeled(text, [r"(?:incident|loss|claim)\s*type", r"type\s*of\s*(?:loss|incident|claim)"], same_line_only=True)),
        "currency": detect_currency(text),
        "claim_amount": _labeled_amount(text, [r"(?:total\s*)?claim(?:ed)?\s*amount", r"amount\s*claimed", r"estimated\s*(?:loss|damage)"]),
        "incident_description": _clean_name(find_labeled(text, [r"description(?:\s*of\s*(?:loss|incident))?"])),
    }


def _other(text: str) -> dict[str, Any]:
    return {"title": _first_line(text)}


def _first_line(text: str) -> str | None:
    for line in _lines(text)[:3]:
        if len(line) > 2 and not re.search(r"invoice|receipt|statement|purchase order|^page", line, re.I):
            return line[:120]
    return None


EXTRACTORS = {
    "invoice": _invoice,
    "receipt": _receipt,
    "purchase_order": _purchase_order,
    "contract": _contract,
    "bank_statement": _bank_statement,
    "insurance_claim": _insurance_claim,
    "other": _other,
}


def summarize(doc_type: str, fields: dict[str, Any], text: str) -> str:
    label = DOC_TYPES[doc_type].label
    f = fields
    money = lambda v: f"{f.get('currency') or ''} {v:,.2f}".strip() if isinstance(v, (int, float)) else "an unknown amount"
    if doc_type == "invoice":
        return f"{label} {f.get('invoice_number') or ''} from {f.get('vendor_name') or 'an unknown vendor'} to {f.get('customer_name') or 'an unknown customer'} for {money(f.get('total'))}, due {f.get('due_date') or 'on an unspecified date'}.".replace("  ", " ")
    if doc_type == "receipt":
        return f"Receipt from {f.get('merchant_name') or 'an unknown merchant'} on {f.get('date') or 'an unknown date'} for {money(f.get('total'))}."
    if doc_type == "purchase_order":
        return f"Purchase order {f.get('po_number') or ''} from {f.get('buyer_name') or 'an unknown buyer'} to {f.get('supplier_name') or 'an unknown supplier'} for {money(f.get('total'))}.".replace("  ", " ")
    if doc_type == "contract":
        parties = " and ".join(f.get("parties") or []) or "unidentified parties"
        return f"{f.get('title') or 'Agreement'} between {parties}, effective {f.get('effective_date') or 'on an unspecified date'}."
    if doc_type == "bank_statement":
        return f"{f.get('bank_name') or 'Bank'} statement for {f.get('account_holder') or 'an unknown holder'}, {f.get('period_start') or '?'} to {f.get('period_end') or '?'}, closing balance {money(f.get('closing_balance'))}."
    if doc_type == "insurance_claim":
        return f"Insurance claim {f.get('claim_number') or ''} by {f.get('claimant_name') or 'an unknown claimant'} for {money(f.get('claim_amount'))} ({f.get('incident_type') or 'incident type not stated'}).".replace("  ", " ")
    snippet = " ".join(text.split())[:160]
    return f"Unclassified document. Begins: \u201c{snippet}\u201d" if snippet else "Unclassified document with no readable text."


class RuleEngine:
    name = "rules"

    def analyze(self, text: str, file_path: Path | None = None, media_type: str | None = None) -> Analysis:
        notes: list[str] = []
        if not text.strip():
            notes.append("No machine-readable text found. Install Tesseract to read scanned documents and images for free.")
            return Analysis("other", 0.0, "No readable text found in this document.", {"title": None}, {}, self.name, notes)
        doc_type, confidence, _ = classify(text)
        fields = EXTRACTORS[doc_type](text)
        field_conf = {k: (0.85 if v not in (None, [], "") else 0.0) for k, v in fields.items()}
        return Analysis(doc_type, confidence, summarize(doc_type, fields, text), fields, field_conf, self.name, notes)


def iso_today() -> str:
    return datetime.now().date().isoformat()
