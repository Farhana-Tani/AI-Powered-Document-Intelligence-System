"""Spreadsheet -> invoices. Supports (a) one row per invoice and (b) one row per line item grouped by
invoice number. Column names are matched against synonyms; nothing is computed or invented."""
import re
from decimal import Decimal

from ..pipeline.spreadsheets import SheetData, cell_str
from ..utils import CURRENCY_CODES, parse_amount, parse_date
from .types import Extraction

SYN = {
    "invoice_number": ["invoice number", "invoice no", "invoice", "inv no", "inv number", "inv", "invoice id", "bill no", "bill number", "document number", "doc no", "invoice ref"],
    "invoice_date": ["invoice date", "date", "issue date", "date of issue", "bill date", "billing date", "inv date", "dated"],
    "supplier_name": ["supplier", "supplier name", "vendor", "vendor name", "seller", "from", "issuer", "billed from"],
    "customer_name": ["customer", "customer name", "client", "client name", "bill to", "buyer", "sold to", "billed to"],
    "subtotal": ["subtotal", "sub total", "net amount", "net total", "amount before tax", "total before tax", "net"],
    "tax": ["tax", "tax amount", "vat", "vat amount", "gst", "sales tax", "total tax", "tax total"],
    "total": ["total", "total amount", "grand total", "invoice total", "amount due", "gross total", "gross amount", "total due", "invoice amount"],
    "currency": ["currency", "curr", "ccy", "currency code"],
    "description": ["description", "item description", "item", "product", "particulars", "details", "line description", "item name"],
    "quantity": ["quantity", "qty", "units", "line qty"],
    "unit_price": ["unit price", "price", "rate", "unit cost", "unit rate", "price per unit"],
    "line_amount": ["line total", "line amount", "amount", "extended price", "ext amount", "item total", "line value"],
}
HEADER_WORDS = {w for v in SYN.values() for w in v}
HEADER_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


def _norm(h):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#]+", " ", str(h).lower().replace("#", " no "))).strip()


def find_header_row(grid):
    best, best_i = 0, None
    for i, row in enumerate(grid[:20]):
        score = sum(_norm(c) in HEADER_WORDS for c in row if cell_str(c))
        if score > best:
            best, best_i = score, i
    return best_i if best >= 2 else None


def map_columns(header):
    cols, used = {}, set()
    norm = [_norm(h) for h in header]
    for field, syns in SYN.items():
        for s in syns:
            for idx, h in enumerate(norm):
                if h == s and idx not in used:
                    cols[field] = idx
                    used.add(idx)
                    break
            if field in cols:
                break
    # layout: plain "total"/"amount" disambiguation for line-level sheets
    if "description" in cols and "total" in cols and "line_amount" not in cols and ("quantity" in cols or "unit_price" in cols):
        if norm[cols["total"]] == "total":
            cols["line_amount"] = cols.pop("total")
    return cols


def _get(row, idx):
    return row[idx] if idx is not None and idx < len(row) else None


def map_sheet(sheet: SheetData, date_order="DMY") -> list[Extraction]:
    h = find_header_row(sheet.grid)
    if h is None:
        return []
    cols = map_columns(sheet.grid[h])
    if "invoice_number" not in cols or not ({"total", "subtotal", "line_amount"} & set(cols)):
        return []
    groups: dict[str, dict] = {}
    order = []
    carry = {}
    for r_i, row in enumerate(sheet.grid[h + 1:], start=h + 2):  # 1-based sheet row numbers
        if not any(cell_str(c) for c in row):
            continue
        inv_no = cell_str(_get(row, cols["invoice_number"]))
        first = cell_str(_get(row, 0)).lower()
        if not inv_no and re.match(r"(grand\s+)?total|subtotal|sum\b", first):
            continue  # footer total row
        if not inv_no:
            inv_no = carry.get("invoice_number", "")  # merged-cell style sheets
        if not inv_no:
            continue
        carry["invoice_number"] = inv_no
        g = groups.get(inv_no)
        if g is None:
            g = groups[inv_no] = {"rows": [], "first_row": r_i}
            order.append(inv_no)
        g["rows"].append((r_i, row))
    out = []
    for inv_no in order:
        g = groups[inv_no]
        ex = Extraction(method="spreadsheet")
        ex.set("invoice_number", inv_no, 0.98, "sheet", f"{sheet.name}!row {g['first_row']}")
        for f in HEADER_FIELDS[1:]:
            if f not in cols:
                continue
            for r_i, row in g["rows"]:
                raw = _get(row, cols[f])
                if raw is None or cell_str(raw) == "":
                    continue
                ev = f"{sheet.name}!row {r_i}"
                if f == "invoice_date":
                    iso, amb = parse_date(raw, date_order)
                    if iso:
                        ex.set(f, iso, 0.7 if amb else 0.98, "sheet", ev)
                elif f in ("subtotal", "tax", "total"):
                    d = parse_amount(raw)
                    if d is not None:
                        ex.set(f, d, 0.98, "sheet", ev)
                elif f == "currency":
                    c = cell_str(raw).upper()
                    if c in CURRENCY_CODES:
                        ex.set(f, c, 0.98, "sheet", ev)
                else:
                    ex.set(f, cell_str(raw), 0.98, "sheet", ev)
                if ex.values[f] is not None:
                    break
        if "description" in cols or "line_amount" in cols:
            for r_i, row in g["rows"]:
                desc = cell_str(_get(row, cols.get("description")))
                amt = parse_amount(_get(row, cols.get("line_amount")))
                qty = parse_amount(_get(row, cols.get("quantity")))
                unit = parse_amount(_get(row, cols.get("unit_price")))
                if not desc and amt is None and qty is None and unit is None:
                    continue
                ex.line_items.append({"description": desc or None, "quantity": qty, "unit_price": unit,
                                      "amount": amt, "confidence": 0.98, "evidence": f"{sheet.name}!row {r_i}"})
        out.append(ex)
    return out
