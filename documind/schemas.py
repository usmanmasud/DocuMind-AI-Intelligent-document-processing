"""Document types and the fields DocuMind extracts for each one."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FieldDef:
    name: str
    label: str
    type: str  # string | date | number | boolean | list | line_items
    required: bool = False
    description: str = ""


@dataclass(frozen=True)
class DocType:
    key: str
    label: str
    description: str
    fields: tuple[FieldDef, ...]


F = FieldDef

DOC_TYPES: dict[str, DocType] = {
    t.key: t
    for t in [
        DocType(
            "invoice",
            "Invoice",
            "A bill from a vendor requesting payment for goods or services.",
            (
                F("invoice_number", "Invoice number", "string", True),
                F("issue_date", "Issue date", "date", True),
                F("due_date", "Due date", "date"),
                F("vendor_name", "Vendor", "string", True),
                F("customer_name", "Bill to", "string"),
                F("po_number", "PO number", "string"),
                F("currency", "Currency", "string", description="ISO 4217 code, e.g. USD"),
                F("subtotal", "Subtotal", "number"),
                F("tax", "Tax", "number"),
                F("total", "Total", "number", True),
                F("line_items", "Line items", "line_items"),
            ),
        ),
        DocType(
            "receipt",
            "Receipt",
            "Proof of a completed purchase or payment.",
            (
                F("merchant_name", "Merchant", "string", True),
                F("date", "Date", "date", True),
                F("currency", "Currency", "string"),
                F("tax", "Tax", "number"),
                F("total", "Total", "number", True),
                F("payment_method", "Payment method", "string"),
            ),
        ),
        DocType(
            "purchase_order",
            "Purchase order",
            "A buyer's order to a supplier for goods or services.",
            (
                F("po_number", "PO number", "string", True),
                F("order_date", "Order date", "date", True),
                F("buyer_name", "Buyer", "string", True),
                F("supplier_name", "Supplier", "string", True),
                F("delivery_date", "Delivery date", "date"),
                F("currency", "Currency", "string"),
                F("total", "Total", "number", True),
                F("line_items", "Line items", "line_items"),
            ),
        ),
        DocType(
            "contract",
            "Contract",
            "A legal agreement between two or more parties.",
            (
                F("title", "Title", "string", True),
                F("parties", "Parties", "list", True),
                F("effective_date", "Effective date", "date", True),
                F("expiration_date", "Expiration date", "date"),
                F("governing_law", "Governing law", "string"),
                F("contract_value", "Contract value", "number"),
                F("currency", "Currency", "string"),
                F("payment_terms", "Payment terms", "string"),
                F("termination_notice_days", "Termination notice (days)", "number"),
                F("auto_renewal", "Auto-renewal", "boolean"),
                F("signatures_present", "Signature block present", "boolean"),
            ),
        ),
        DocType(
            "bank_statement",
            "Bank statement",
            "A periodic summary of transactions on a bank account.",
            (
                F("bank_name", "Bank", "string", True),
                F("account_holder", "Account holder", "string", True),
                F("account_number", "Account number (masked)", "string"),
                F("period_start", "Period start", "date", True),
                F("period_end", "Period end", "date", True),
                F("currency", "Currency", "string"),
                F("opening_balance", "Opening balance", "number", True),
                F("total_credits", "Total credits", "number"),
                F("total_debits", "Total debits", "number"),
                F("closing_balance", "Closing balance", "number", True),
            ),
        ),
        DocType(
            "insurance_claim",
            "Insurance claim",
            "A request to an insurer for payment under a policy.",
            (
                F("claim_number", "Claim number", "string", True),
                F("policy_number", "Policy number", "string", True),
                F("claimant_name", "Claimant", "string", True),
                F("incident_date", "Incident date", "date", True),
                F("incident_type", "Incident type", "string"),
                F("currency", "Currency", "string"),
                F("claim_amount", "Claim amount", "number", True),
                F("incident_description", "Description", "string"),
            ),
        ),
        DocType(
            "other",
            "Other",
            "Any document that does not fit the types above.",
            (F("title", "Title", "string"),),
        ),
    ]
}


def doc_type_options() -> list[dict[str, Any]]:
    return [
        {
            "key": t.key,
            "label": t.label,
            "description": t.description,
            "fields": [f.__dict__ for f in t.fields],
        }
        for t in DOC_TYPES.values()
    ]


def get_doc_type(key: str | None) -> DocType:
    return DOC_TYPES.get(key or "other", DOC_TYPES["other"])


def coerce_value(field: FieldDef, value: Any) -> Any:
    """Normalise a value supplied by a reviewer or an engine to the field's type."""
    if value is None or value == "":
        return None
    if field.type == "number":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        cleaned = str(value).replace(",", "").replace("$", "").replace("€", "").replace("£", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    if field.type == "boolean":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"true", "yes", "1", "y"}
    if field.type == "list":
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        return [p.strip() for p in str(value).split(";") if p.strip()]
    if field.type == "line_items":
        return value if isinstance(value, list) else None
    return str(value).strip()
