"""Rule-based routing of processed documents to work queues."""

from __future__ import annotations

from typing import Any

OPERATORS = ["eq", "neq", "gt", "gte", "lt", "lte", "contains", "exists", "missing", "in"]
DEFAULT_QUEUE = "general-inbox"
REVIEW_QUEUES = {"exceptions", "manual-review"}

DEFAULT_RULES: list[dict[str, Any]] = [
    {"name": "Validation errors go to exceptions", "priority": 10, "queue": "exceptions",
     "conditions": [{"field": "validation_status", "op": "eq", "value": "failed"}]},
    {"name": "Low-confidence classification", "priority": 20, "queue": "manual-review",
     "conditions": [{"field": "confidence", "op": "lt", "value": 0.6}]},
    {"name": "High-value invoices need finance approval", "priority": 30, "queue": "finance-approval",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "invoice"},
                    {"field": "fields.total", "op": "gt", "value": 10000}]},
    {"name": "Large insurance claims are investigated", "priority": 40, "queue": "claims-investigation",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "insurance_claim"},
                    {"field": "fields.claim_amount", "op": "gt", "value": 25000}]},
    {"name": "Contracts go to legal", "priority": 50, "queue": "legal-review",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "contract"}]},
    {"name": "Invoices go to accounts payable", "priority": 60, "queue": "accounts-payable",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "invoice"}]},
    {"name": "Purchase orders go to procurement", "priority": 70, "queue": "procurement",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "purchase_order"}]},
    {"name": "Claims go to claims processing", "priority": 80, "queue": "claims-processing",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "insurance_claim"}]},
    {"name": "Bank statements go to finance operations", "priority": 90, "queue": "finance-ops",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "bank_statement"}]},
    {"name": "Receipts go to expenses", "priority": 100, "queue": "expenses",
     "conditions": [{"field": "doc_type", "op": "eq", "value": "receipt"}]},
]


def _resolve(context: dict[str, Any], path: str) -> Any:
    value: Any = context
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _as_number(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def condition_matches(context: dict[str, Any], cond: dict[str, Any]) -> bool:
    actual = _resolve(context, cond.get("field", ""))
    op = cond.get("op", "eq")
    expected = cond.get("value")
    if op == "exists":
        return actual not in (None, "", [])
    if op == "missing":
        return actual in (None, "", [])
    if actual is None:
        return False
    if op in {"gt", "gte", "lt", "lte"}:
        a, b = _as_number(actual), _as_number(expected)
        if a is None or b is None:
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op == "contains":
        if isinstance(actual, list):
            return any(str(expected).lower() in str(x).lower() for x in actual)
        return str(expected).lower() in str(actual).lower()
    if op == "in":
        options = expected if isinstance(expected, list) else [s.strip() for s in str(expected).split(",")]
        return str(actual).lower() in {str(o).lower() for o in options}
    a, b = _as_number(actual), _as_number(expected)
    equal = (a == b) if a is not None and b is not None else str(actual).lower() == str(expected).lower()
    return equal if op == "eq" else not equal


def route(context: dict[str, Any], rules: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
    """Return (queue, matched_rule). Rules are tried in priority order; all conditions must match."""
    for rule in sorted((r for r in rules if r.get("enabled", True)), key=lambda r: r.get("priority", 0)):
        conditions = rule.get("conditions") or []
        if conditions and all(condition_matches(context, c) for c in conditions):
            return rule["queue"], rule
    return DEFAULT_QUEUE, None


def validate_rule(rule: dict[str, Any]) -> list[str]:
    errors = []
    if not str(rule.get("name", "")).strip():
        errors.append("name is required")
    if not str(rule.get("queue", "")).strip():
        errors.append("queue is required")
    conditions = rule.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        errors.append("at least one condition is required")
    else:
        for i, c in enumerate(conditions, start=1):
            if not isinstance(c, dict) or not str(c.get("field", "")).strip():
                errors.append(f"condition {i}: field is required")
            elif c.get("op") not in OPERATORS:
                errors.append(f"condition {i}: op must be one of {', '.join(OPERATORS)}")
    return errors
