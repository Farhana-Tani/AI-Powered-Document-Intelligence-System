"""Deterministic, label-driven extractor. Returns None for anything it cannot find: it never guesses a value
from nothing. Used on its own (EXTRACTION_MODE=rules) and as the cross-check / fallback for the LLM."""
import re
from collections import Counter
from decimal import Decimal

from ..utils import CURRENCY_CODES, NUM_TOKEN, SYMBOLS, find_dates, parse_amount
from .types import Extraction

_INV_LABEL = re.compile(
    r"\b(?:tax\s+)?(?:invoice|inv|bill|receipt|document)\s*(?:no\.?|number|num\.?|#|id|ref)\s*[:.#\-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9\-/_.]{1,30})", re.I)
_INV_BARE = re.compile(r"\b((?:INV|BILL|RCPT|RC|IN)[-/]?[A-Z0-9]*\d[A-Z0-9\-/]{1,25})\b")
_SKIP_SUPPLIER = re.compile(r"^(?:tax\s+)?(?:invoice|receipt|bill|credit\s*note|statement|page\b|original|copy|duplicate)", re.I)
_SUPPLIER_LABEL = re.compile(r"^(?:supplier|vendor|seller|from|sold\s*by|issued\s*by|billed\s*from|payee)\s*(?:name)?\s*[:\-]\s*(.*)$", re.I)
_CUSTOMER_LABELS = [
    re.compile(r"^(?:bill(?:ed)?\s*to|invoice\s*to)\s*[:\-]?\s*(.*)$", re.I),
    re.compile(r"^(?:customer|client|buyer|sold\s*to)(?!\s*(?:id|no\b|number|code|ref|vat|tax))\s*(?:name)?\s*[:\-]\s*(.*)$", re.I),
]
_DATE_LABEL = re.compile(r"\b(invoice\s*date|date\s*of\s*issue|issue\s*date|billing\s*date|bill\s*date|dated|date)\b\s*[:\-]?\s*(.*)", re.I)
_SUB = re.compile(r"^(?:sub[\s\-]?total|net\s*(?:amount|total)|(?:total|amount)\s*before\s*tax)\b", re.I)
_TAX = re.compile(r"^(?:total\s+)?(?:sales\s+tax|vat|gst|igst|cgst|sgst|tax)\b(?!\s*(?:invoice|id|no\b|number|reg|registration|code))", re.I)
_TOTAL_HI = re.compile(r"^(?:grand\s+total|invoice\s+total|total\s+amount|total\s+\(?incl|total\s*:|total\b(?!\s*(?:qty|quantity|items|weight|tax|vat|gst|due)))", re.I)
_TOTAL_LO = re.compile(r"^(?:total\s+due|amount\s+(?:due|payable)|balance\s+(?:due|payable)|total\s+payable)\b", re.I)
_STOP = re.compile(r"^(?:notes?|terms|payment\s+(?:terms|details|info)|bank|thank|remarks?)\b", re.I)
_PCT = re.compile(r"\(?\s*\d+(?:\.\d+)?\s*%\s*\)?")


def _cells(line):
    return [c for c in re.split(r"\s{2,}", line.strip()) if c]


def _amount_from(rest):
    rest = _PCT.sub(" ", rest)
    toks = NUM_TOKEN.findall(rest)
    for t in reversed(toks):
        d = parse_amount(t)
        if d is not None:
            neg = bool(re.search(r"[\-−(]\s*[^\d\s]?\s*" + re.escape(t), rest))
            return -d if neg and d > 0 else d
    return None


def find_invoice_number(text):
    """(value, confidence, evidence) for the first plausible invoice number."""
    for m in _INV_LABEL.finditer(text):
        v = m[1].rstrip(".-/_")
        if re.search(r"\d", v) and not re.fullmatch(r"(?i)date|due|to", v):
            return v, 0.92, m[0].strip()
    for m in _INV_BARE.finditer(text):
        return m[1], 0.6, m[0]
    return None, 0, None


def _detect_currency(text, lines):
    m = re.search(r"(?im)\bcurrency\s*[:\-]?\s*([A-Z]{3})\b", text)
    if m and m[1].upper() in CURRENCY_CODES:
        return m[1].upper(), 0.95, m[0]
    codes = Counter(c for c in re.findall(r"\b([A-Z]{3})\b", text) if c in CURRENCY_CODES)
    if codes:
        c, n = codes.most_common(1)[0]
        return c, 0.9, f"'{c}' appears {n}x"
    if re.search(r"(?i)\b(?:tk\.?|taka)\b", text):
        return "BDT", 0.75, "Tk/Taka"
    syms = Counter(ch for ch in text if ch in SYMBOLS)
    if syms:
        ch = syms.most_common(1)[0][0]
        code, conf = SYMBOLS[ch]
        return code, conf, f"symbol {ch}"
    return None, 0, None


def _find_party(lines, patterns, first_only_label=True):
    for i, line in enumerate(lines):
        cells = _cells(line)
        for ci, cell in enumerate(cells):
            for pat in patterns:
                m = pat.match(cell)
                if not m:
                    continue
                val = m.group(1).strip()
                if not val and ci + 1 < len(cells):
                    val = cells[ci + 1]
                if not val:
                    for nxt in lines[i + 1:i + 3]:
                        c2 = _cells(nxt)
                        if c2:
                            val = c2[0]
                            break
                if val and not re.fullmatch(r"[\d\W]+", val):
                    return val, line.strip()
    return None, None


def _classify(cell):
    c = cell.strip()
    if _SUB.match(c):
        return "subtotal", 2
    if _TAX.match(c):
        return "tax", 2
    if _TOTAL_LO.match(c):
        return "total", 1
    if _TOTAL_HI.match(c):
        return "total", 2
    return None, 0


def extract_line_items(lines):
    """Parse the table between the header row and the totals block."""
    hdr_i = None
    for i, line in enumerate(lines):
        low = line.lower()
        hits = sum(k in low for k in ("description", "item", "particulars", "qty", "quantity", "unit price", "price", "rate", "amount"))
        if hits >= 2 and re.search(r"description|item|particulars|product", low):
            hdr_i = i
            break
    if hdr_i is None:
        return []
    hdr = lines[hdr_i].lower()
    names = []
    for key, name in [("qty", "quantity"), ("quantity", "quantity"), ("unit price", "unit_price"), ("price", "unit_price"),
                      ("rate", "unit_price"), ("amount", "amount"), ("total", "amount")]:
        pos = hdr.find(key)
        if pos >= 0 and name not in [n for _, n in names]:
            names.append((pos, name))
    m = re.search(r"\b[aoqg0]ty\b|\bqnty\b", hdr)  # OCR reads "Qty" as "aty"/"oty"/"gty"
    if m and "quantity" not in [n for _, n in names]:
        names.append((m.start(), "quantity"))
    names = [n for _, n in sorted(names)]
    if "unit_price" in names and "amount" in names and "quantity" not in names:
        names.insert(names.index("unit_price"), "quantity")  # column header unreadable, tokens still line up
    if not names:
        names = ["quantity", "unit_price", "amount"]
    items = []
    for line in lines[hdr_i + 1:]:
        cl = _cells(line)
        if not cl:
            continue
        if any(_classify(c)[0] for c in cl[:1]) or _STOP.match(line.strip()):
            break
        toks = line.split()
        nums = []
        while toks and len(nums) < len(names):
            t = re.sub(r"^[$€£৳₹¥]|^(?:[A-Z]{3})$", "", toks[-1])
            if t == "" and len(toks[-1]) <= 1:
                toks.pop()
                continue
            v = parse_amount(t) if re.search(r"\d", t) else None
            if v is None:
                break
            nums.insert(0, v)
            toks.pop()
        desc = " ".join(toks).strip()
        if not nums:
            if items and desc and not re.search(r"\d{2,}", desc):  # wrapped description
                items[-1]["description"] += " " + desc
            continue
        if not desc:
            continue
        item = {"description": desc, "quantity": None, "unit_price": None, "amount": None, "confidence": 0.8}
        for nm, v in zip(names[-len(nums):], nums):
            item[nm] = v
        if len(nums) == 1:
            item["amount"] = nums[0]
            item["quantity"] = item["unit_price"] = None
        items.append(item)
    return items


def extract(text: str, date_order="DMY") -> Extraction:
    ex = Extraction(method="rules")
    lines = [l.rstrip() for l in text.splitlines() if l.strip()]
    # invoice number
    v, c, ev = find_invoice_number(text)
    if v:
        ex.set("invoice_number", v, c, "rule", ev)
    # date: labelled first
    for line in lines:
        if re.search(r"\bdue\b", line, re.I) and not re.search(r"invoice\s*date", line, re.I):
            continue
        m = _DATE_LABEL.search(line)
        if m:
            found = find_dates(m[2], date_order)
            if found:
                _, iso, amb = found[0]
                ex.set("invoice_date", iso, 0.6 if amb else 0.92, "rule", line.strip())
                break
    if ex.values["invoice_date"] is None:
        for line in lines[:30]:
            found = find_dates(line, date_order)
            if found and not re.search(r"\bdue\b", line, re.I):
                ex.set("invoice_date", found[0][1], 0.5, "rule", line.strip())
                break
    # supplier
    sup_pat = [_SUPPLIER_LABEL]
    val, ev = _find_party(lines, sup_pat)
    if val:
        ex.set("supplier_name", _cells(val)[0], 0.88, "rule", ev)
    else:
        for line in lines[:8]:
            cell = _cells(line)[0]
            if _SKIP_SUPPLIER.match(cell) or len(cell) < 3 or len(cell) > 70 or sum(ch.isdigit() for ch in cell) > 4:
                continue
            if re.match(r"(?i)(bill|ship|sold|date|invoice|customer|client|due|page)", cell):
                continue
            ex.set("supplier_name", cell, 0.65, "rule", f"letterhead: {line.strip()}")
            break
    # customer
    val, ev = _find_party(lines, _CUSTOMER_LABELS)
    if val:
        ex.set("customer_name", _cells(val)[0], 0.85, "rule", ev)
    # currency
    code, conf, ev = _detect_currency(text, lines)
    if code:
        ex.set("currency", code, conf, "rule", ev)
    # totals
    best = {}
    for line in lines:
        cells = _cells(line)
        if not cells:
            continue
        kind, prio = _classify(cells[0])
        if not kind:
            continue
        label_len = len(re.match(r"[^\d$€£৳₹¥(\-]*", cells[0])[0])
        rest = line.strip()[label_len:]
        if len(cells) > 1 and not re.search(r"\d", cells[0]):
            rest = " ".join(cells[1:])
        amt = _amount_from(rest)
        if amt is None:
            continue
        cur = best.get(kind)
        if cur is None or prio >= cur[0]:
            best[kind] = (prio, amt, line.strip())
    for kind, (prio, amt, ev) in best.items():
        ex.set(kind, amt, 0.9 if prio == 2 else 0.75, "rule", ev)
    items = extract_line_items(lines)
    ex.line_items = items
    return ex
