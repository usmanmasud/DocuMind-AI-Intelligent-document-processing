"""Business-rule validation of extracted fields."""

from __future__ import annotations

from datetime import date
from typing import Any

from .schemas import get_doc_type

TOLERANCE = 0.02


def _issue(severity: str, code: str, message: str, field: str | None = None) -> dict[str, Any]:
    return {"severity": severity, "code": code, "message": message, "field": field}


def _date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(TOLERANCE, abs(b) * 0.0001)


def _money(v: float) -> str:
    return f"{v:,.2f}"


def validate(doc_type: str, fields: dict[str, Any], field_confidence: dict[str, float] | None = None,
             today: date | None = None) -> list[dict[str, Any]]:
    today = today or date.today()
    dt = get_doc_type(doc_type)
    issues: list[dict[str, Any]] = []
    conf = field_confidence or {}

    for f in dt.fields:
        value = fields.get(f.name)
        if f.required and value in (None, "", []):
            issues.append(_issue("error", "missing_required", f"{f.label} is required but was not found.", f.name))
            continue
        if value in (None, "", []):
            continue
        if f.type == "date" and _date(value) is None:
            issues.append(_issue("error", "invalid_date", f"{f.label} is not a valid date: {value}", f.name))
        if f.type == "number" and _num(value) is None:
            issues.append(_issue("error", "invalid_number", f"{f.label} is not a number: {value}", f.name))
        c = conf.get(f.name)
        if c is not None and 0 < c < 0.7:
            issues.append(_issue("warning", "low_confidence", f"{f.label} was extracted with low confidence.", f.name))

    checker = CHECKS.get(dt.key)
    if checker:
        issues.extend(checker(fields, today))
    return issues


def _line_items_checks(fields: dict[str, Any], target_name: str, target: float | None) -> list[dict[str, Any]]:
    issues = []
    items = fields.get("line_items") or []
    if not items:
        return issues
    total = 0.0
    for i, item in enumerate(items, start=1):
        qty, price, amount = _num(item.get("quantity")), _num(item.get("unit_price")), _num(item.get("amount"))
        if qty is not None and price is not None and amount is not None and not _close(qty * price, amount):
            issues.append(_issue("error", "line_item_math",
                                 f"Line {i} ({item.get('description', '')}): {qty:g} x {_money(price)} = {_money(qty * price)}, "
                                 f"but the line shows {_money(amount)}.", "line_items"))
        if amount is not None:
            total += amount
    if target is not None and not _close(total, target):
        issues.append(_issue("error", "line_items_sum",
                             f"Line items add up to {_money(total)}, but the {target_name} is {_money(target)}.", "line_items"))
    return issues


def _invoice(f: dict[str, Any], today: date) -> list[dict[str, Any]]:
    issues = []
    subtotal, tax, total = _num(f.get("subtotal")), _num(f.get("tax")), _num(f.get("total"))
    if subtotal is not None and total is not None:
        expected = subtotal + (tax or 0)
        if not _close(expected, total):
            issues.append(_issue("error", "total_mismatch",
                                 f"Subtotal {_money(subtotal)} + tax {_money(tax or 0)} = {_money(expected)}, but the total is {_money(total)}.", "total"))
    if total is not None and total <= 0:
        issues.append(_issue("error", "non_positive_total", "The invoice total must be greater than zero.", "total"))
    issues += _line_items_checks(f, "subtotal" if subtotal is not None else "total", subtotal if subtotal is not None else total)
    issued, due = _date(f.get("issue_date")), _date(f.get("due_date"))
    if issued and due and due < issued:
        issues.append(_issue("error", "due_before_issue", "The due date is before the issue date.", "due_date"))
    if issued and issued > today:
        issues.append(_issue("warning", "future_date", "The issue date is in the future.", "issue_date"))
    if due and due < today:
        issues.append(_issue("warning", "overdue", f"Payment was due on {due.isoformat()}.", "due_date"))
    if not f.get("po_number"):
        issues.append(_issue("warning", "no_po", "No purchase order number: the invoice cannot be matched to a PO.", "po_number"))
    return issues


def _receipt(f: dict[str, Any], today: date) -> list[dict[str, Any]]:
    issues = []
    total = _num(f.get("total"))
    if total is not None and total <= 0:
        issues.append(_issue("error", "non_positive_total", "The receipt total must be greater than zero.", "total"))
    d = _date(f.get("date"))
    if d and d > today:
        issues.append(_issue("warning", "future_date", "The receipt date is in the future.", "date"))
    return issues


def _purchase_order(f: dict[str, Any], today: date) -> list[dict[str, Any]]:
    issues = _line_items_checks(f, "total", _num(f.get("total")))
    od, dd = _date(f.get("order_date")), _date(f.get("delivery_date"))
    if od and dd and dd < od:
        issues.append(_issue("error", "delivery_before_order", "The delivery date is before the order date.", "delivery_date"))
    return issues


def _contract(f: dict[str, Any], today: date) -> list[dict[str, Any]]:
    issues = []
    eff, exp = _date(f.get("effective_date")), _date(f.get("expiration_date"))
    if eff and exp and exp <= eff:
        issues.append(_issue("error", "expires_before_effective", "The contract expires on or before its effective date.", "expiration_date"))
    if exp and exp < today:
        issues.append(_issue("warning", "expired", f"The contract expired on {exp.isoformat()}.", "expiration_date"))
    elif exp and (exp - today).days <= 60:
        issues.append(_issue("warning", "expiring_soon", f"The contract expires in {(exp - today).days} days.", "expiration_date"))
    parties = f.get("parties") or []
    if parties and len(parties) < 2:
        issues.append(_issue("warning", "single_party", "Only one party was identified.", "parties"))
    if f.get("signatures_present") is False:
        issues.append(_issue("warning", "no_signatures", "No signature block was found.", "signatures_present"))
    if f.get("auto_renewal"):
        issues.append(_issue("warning", "auto_renewal", "The contract renews automatically; diary the notice deadline.", "auto_renewal"))
    if not f.get("governing_law"):
        issues.append(_issue("warning", "no_governing_law", "No governing-law clause was found.", "governing_law"))
    return issues


def _bank_statement(f: dict[str, Any], today: date) -> list[dict[str, Any]]:
    issues = []
    opening, credits, debits, closing = (_num(f.get(k)) for k in ("opening_balance", "total_credits", "total_debits", "closing_balance"))
    if None not in (opening, credits, debits, closing):
        expected = opening + credits - abs(debits)
        if not _close(expected, closing):
            issues.append(_issue("error", "balance_mismatch",
                                 f"Opening {_money(opening)} + credits {_money(credits)} - debits {_money(abs(debits))} = {_money(expected)}, "
                                 f"but the closing balance is {_money(closing)}.", "closing_balance"))
    start, end = _date(f.get("period_start")), _date(f.get("period_end"))
    if start and end and end < start:
        issues.append(_issue("error", "period_reversed", "The statement period ends before it starts.", "period_end"))
    if closing is not None and closing < 0:
        issues.append(_issue("warning", "overdrawn", "The account is overdrawn at the end of the period.", "closing_balance"))
    return issues


def _insurance_claim(f: dict[str, Any], today: date) -> list[dict[str, Any]]:
    issues = []
    amount = _num(f.get("claim_amount"))
    if amount is not None and amount <= 0:
        issues.append(_issue("error", "non_positive_amount", "The claim amount must be greater than zero.", "claim_amount"))
    d = _date(f.get("incident_date"))
    if d and d > today:
        issues.append(_issue("error", "future_incident", "The incident date is in the future.", "incident_date"))
    elif d and (today - d).days > 365:
        issues.append(_issue("warning", "late_claim", "The incident happened more than a year ago (late notification).", "incident_date"))
    return issues


CHECKS = {
    "invoice": _invoice,
    "receipt": _receipt,
    "purchase_order": _purchase_order,
    "contract": _contract,
    "bank_statement": _bank_statement,
    "insurance_claim": _insurance_claim,
}


def validation_status(issues: list[dict[str, Any]]) -> str:
    if any(i["severity"] == "error" for i in issues):
        return "failed"
    if issues:
        return "warnings"
    return "passed"
