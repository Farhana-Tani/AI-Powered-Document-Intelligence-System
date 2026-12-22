"""Validation rules. `validate()` is pure (no DB) so every rule is unit-testable; `find_duplicates` does the lookup."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .utils import CURRENCY_CODES, norm_key

D = Decimal
TOL = D("0.02")
REQUIRED_ERRORS = ["invoice_number", "invoice_date", "supplier_name", "total"]
REQUIRED_WARNINGS = ["customer_name", "currency", "subtotal", "tax"]


@dataclass
class Issue:
    code: str
    severity: str  # error | warning
    field: str | None
    message: str


def _d(v):
    return None if v is None else D(str(v))


def validate(v: dict, line_items: list, meta: dict, duplicates: list | None = None, low_conf=0.6,
             today: date | None = None, ocr_low=False) -> list[Issue]:
    """v: field values (Decimal/str/None); duplicates: list of dicts {id, filename, total} of EARLIER matching invoices."""
    out: list[Issue] = []
    add = lambda c, s, f, m: out.append(Issue(c, s, f, m))
    today = today or date.today()

    for f in REQUIRED_ERRORS:
        if v.get(f) in (None, ""):
            add("MISSING_FIELD", "error", f, f"Required field '{f}' is missing")
    for f in REQUIRED_WARNINGS:
        if v.get(f) in (None, ""):
            add("MISSING_FIELD", "warning", f, f"Field '{f}' is missing")
    if not line_items:
        add("MISSING_FIELD", "warning", "line_items", "No line items were found")

    sub, tax, total = _d(v.get("subtotal")), _d(v.get("tax")), _d(v.get("total"))
    for f, val in (("subtotal", sub), ("tax", tax), ("total", total)):
        if val is not None and val < 0:
            add("INVALID_NUMBER", "error", f, f"'{f}' is negative ({val})")
    if total is not None and total == 0:
        add("INVALID_NUMBER", "warning", "total", "Total is zero")
    if v.get("currency") and str(v["currency"]).upper() not in CURRENCY_CODES:
        add("INVALID_CURRENCY", "error", "currency", f"'{v['currency']}' is not a known ISO-4217 currency code")

    iso = v.get("invoice_date")
    if iso:
        try:
            dt = date.fromisoformat(str(iso))
            if dt > today + timedelta(days=1):
                add("INVALID_DATE", "warning", "invoice_date", f"Invoice date {iso} is in the future")
            if dt.year < 1990:
                add("INVALID_DATE", "error", "invoice_date", f"Invoice date {iso} is implausibly old")
        except ValueError:
            add("INVALID_DATE", "error", "invoice_date", f"'{iso}' is not a valid date")

    # line item arithmetic
    amounts = []
    for i, it in enumerate(line_items, 1):
        q, u, a = _d(it.get("quantity")), _d(it.get("unit_price")), _d(it.get("amount"))
        if a is not None:
            amounts.append(a)
        if q is not None and q <= 0:
            add("INVALID_NUMBER", "error", "line_items", f"Line {i}: quantity {q} is not positive")
        if a is not None and a < 0:
            add("INVALID_NUMBER", "warning", "line_items", f"Line {i}: negative amount {a}")
        if q is not None and u is not None and a is not None:
            tol = max(TOL, abs(q) * D("0.005"))
            if abs(q * u - a) > tol:
                add("LINE_ITEM_MISMATCH", "error", "line_items",
                    f"Line {i} ('{(it.get('description') or '')[:30]}'): {q} × {u} = {q * u}, but amount is {a}")
    if amounts and len(amounts) == len(line_items):
        s = sum(amounts)
        if sub is not None:
            if abs(s - sub) > max(TOL, D("0.005") * len(amounts)):
                add("SUBTOTAL_MISMATCH", "error", "subtotal", f"Line items sum to {s}, but subtotal is {sub}")
        base_for_total = sub if sub is not None else s
    else:
        base_for_total = sub
    if base_for_total is not None and total is not None:
        expected = base_for_total + (tax or D(0))
        if abs(expected - total) > TOL:
            hint = "" if tax is not None else " (no tax amount found)"
            add("TOTAL_MISMATCH", "error", "total",
                f"Subtotal {base_for_total} + tax {tax or 0} = {expected}, but total is {total}{hint}")
    if sub and tax is not None and sub > 0 and tax / sub > D("0.35"):
        add("TAX_RATE_SUSPICIOUS", "warning", "tax", f"Tax is {tax / sub * 100:.1f}% of subtotal")

    out.extend(duplicate_issues(total, duplicates))

    for f, m in meta.items():
        if v.get(f) is not None and m.get("confidence", 1) < low_conf:
            alt = m.get("alternative")
            extra = f"; rule-based extraction read '{alt['value']}'" if alt else ""
            add("LOW_CONFIDENCE", "warning", f, f"'{f}' extracted with low confidence ({m['confidence']:.2f}){extra}")
    if ocr_low:
        add("LOW_OCR_QUALITY", "warning", None, "Scan quality is poor; verify all values against the source image")
    return out


def duplicate_issues(total, duplicates) -> list[Issue]:
    out = []
    for d in duplicates or []:
        same = d.get("total") is not None and total is not None and abs(_d(d["total"]) - total) <= TOL
        if same:
            out.append(Issue("DUPLICATE_INVOICE", "error", "invoice_number",
                             f"Same invoice number and supplier already recorded in '{d['filename']}' (invoice {d['id'][:8]})"))
        else:
            out.append(Issue("CONFLICTING_DUPLICATE", "error", "invoice_number",
                             f"Invoice number already recorded in '{d['filename']}' with a different total ({d.get('total')})"))
    return out


def needs_review(issues: list[Issue]) -> bool:
    return any(i.severity == "error" or i.code in ("LOW_CONFIDENCE", "LOW_OCR_QUALITY", "UNGROUNDED_VALUE") for i in issues)
