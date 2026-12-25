"""Compare two documents: field differences, text differences, and invoice/PO matching."""

from __future__ import annotations

import difflib
import re
from typing import Any

from .schemas import get_doc_type


def _norm(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, str):
        return " ".join(v.lower().split())
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def _names_match(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    strip = lambda s: re.sub(r"\b(inc|llc|ltd|limited|corp|corporation|co|plc|gmbh)\b|[^a-z0-9 ]", "", s.lower()).split()
    return " ".join(strip(a)) == " ".join(strip(b))


def compare_documents(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    fa, fb = a.get("fields") or {}, b.get("fields") or {}
    labels = {f.name: f.label for f in get_doc_type(a.get("doc_type")).fields}
    labels.update({f.name: f.label for f in get_doc_type(b.get("doc_type")).fields})
    field_diffs = []
    for name in list(dict.fromkeys([*fa.keys(), *fb.keys()])):
        if name == "line_items":
            continue
        va, vb = fa.get(name), fb.get(name)
        if va in (None, "", []) and vb in (None, "", []):
            continue
        status = "same" if _norm(va) == _norm(vb) else ("only_a" if name not in fb else "only_b" if name not in fa else "changed")
        field_diffs.append({"field": name, "label": labels.get(name, name), "a": va, "b": vb, "status": status})

    text_a = (a.get("text") or "").splitlines()
    text_b = (b.get("text") or "").splitlines()
    # Similarity is measured on words: PDF line wrapping makes line-level ratios misleading.
    matcher = difflib.SequenceMatcher(None, (a.get("text") or "").split(), (b.get("text") or "").split(), autojunk=False)
    diff_lines = list(difflib.unified_diff(text_a, text_b, fromfile=a.get("filename", "A"), tofile=b.get("filename", "B"), lineterm="", n=1))
    added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))

    result: dict[str, Any] = {
        "a": {"id": a["id"], "filename": a.get("filename"), "doc_type": a.get("doc_type")},
        "b": {"id": b["id"], "filename": b.get("filename"), "doc_type": b.get("doc_type")},
        "same_type": a.get("doc_type") == b.get("doc_type"),
        "text_similarity": round(matcher.ratio(), 3),
        "lines_added": added,
        "lines_removed": removed,
        "field_diffs": field_diffs,
        "text_diff": diff_lines[:800],
        "match": None,
    }
    types = {a.get("doc_type"), b.get("doc_type")}
    if types == {"invoice", "purchase_order"}:
        inv, po = (a, b) if a.get("doc_type") == "invoice" else (b, a)
        result["match"] = invoice_po_match(inv.get("fields") or {}, po.get("fields") or {})
    return result


def invoice_po_match(inv: dict[str, Any], po: dict[str, Any]) -> dict[str, Any]:
    checks = []

    def check(name: str, ok: bool | None, detail: str) -> None:
        checks.append({"check": name, "status": "unknown" if ok is None else "pass" if ok else "fail", "detail": detail})

    ip, pp = inv.get("po_number"), po.get("po_number")
    check("PO number", (_norm(ip) == _norm(pp)) if ip and pp else None, f"Invoice references {ip or '—'}; PO is {pp or '—'}")
    iv, ps = inv.get("vendor_name"), po.get("supplier_name")
    check("Vendor", _names_match(iv, ps) if iv and ps else None, f"Invoice vendor {iv or '—'}; PO supplier {ps or '—'}")
    it = inv.get("subtotal") if inv.get("subtotal") is not None else inv.get("total")
    pt = po.get("total")
    if isinstance(it, (int, float)) and isinstance(pt, (int, float)):
        check("Amount", it <= pt + 0.01, f"Invoiced {it:,.2f} against PO total {pt:,.2f}" + (" (over the PO)" if it > pt + 0.01 else ""))
    else:
        check("Amount", None, "Amounts not available on both documents")
    statuses = {c["status"] for c in checks}
    overall = "fail" if "fail" in statuses else "partial" if "unknown" in statuses else "pass"
    return {"overall": overall, "checks": checks}
