"""Parsing helpers shared by rules, spreadsheets, validation and tests."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

CURRENCY_CODES = set("""USD EUR GBP JPY CNY INR BDT PKR LKR NPR AUD CAD NZD CHF SEK NOK DKK PLN CZK HUF RON BGN TRY RUB UAH
AED SAR QAR KWD BHD OMR ILS EGP ZAR NGN KES GHS MAD TND DZD BRL MXN ARS CLP COP PEN HKD SGD MYR THB IDR PHP VND KRW TWD
MMK KHR LAK ISK HRK RSD""".split())
SYMBOLS = {"€": ("EUR", 0.85), "£": ("GBP", 0.85), "৳": ("BDT", 0.85), "₹": ("INR", 0.85),
           "$": ("USD", 0.7), "¥": ("JPY", 0.55)}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

NUM_TOKEN = re.compile(r"\d[\d,.]*\d|\d")


def parse_amount(value):
    """'$1,234.50' / '1.234,50' / '(12.00)' / 12 -> Decimal, or None. Never guesses on garbage."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value))
            return d if d.is_finite() else None
        except InvalidOperation:
            return None
    s = str(value).strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.endswith("-") or s.startswith("−")
    s = re.sub(r"[A-Za-z$€£৳₹¥\s\u00a0()\-−+]", "", s)
    if not s or not re.fullmatch(r"[\d.,]+", s) or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        thou = "." if dec == "," else ","
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", s):
            s = s.replace(",", "")
        elif re.fullmatch(r"\d+,\d{1,4}", s):
            s = s.replace(",", ".")
        else:
            return None
    elif s.count(".") > 1:
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
            s = s.replace(".", "")
        else:
            return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def _mk(y, m, d):
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


_ISO = re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")
_NUM = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b")
_DMON = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-]+([A-Za-z]{3,9})\.?,?[\s\-]+(\d{4})\b")
_MDY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")


def find_dates(text, order="DMY"):
    """All dates in text as (position, iso, ambiguous)."""
    out = []
    for m in _ISO.finditer(text):
        d = _mk(m[1], m[2], m[3])
        if d:
            out.append((m.start(), d.isoformat(), False))
    for m in _NUM.finditer(text):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y = y + 2000 if y < 100 else y
        if a > 12 and b <= 12:
            d, amb = _mk(y, b, a), False
        elif b > 12 and a <= 12:
            d, amb = _mk(y, a, b), False
        else:
            d = _mk(y, b, a) if order == "DMY" else _mk(y, a, b)
            amb = a != b
        if d:
            out.append((m.start(), d.isoformat(), amb))
    for m in _DMON.finditer(text):
        mon = MONTHS.get(m[2][:3].lower())
        d = _mk(m[3], mon, m[1]) if mon else None
        if d:
            out.append((m.start(), d.isoformat(), False))
    for m in _MDY.finditer(text):
        mon = MONTHS.get(m[1][:3].lower())
        d = _mk(m[3], mon, m[2]) if mon else None
        if d:
            out.append((m.start(), d.isoformat(), False))
    return sorted(out)


def parse_date(value, order="DMY"):
    """Return (iso, ambiguous) or (None, False)."""
    if value is None:
        return None, False
    if isinstance(value, datetime):
        return value.date().isoformat(), False
    if isinstance(value, date):
        return value.isoformat(), False
    found = find_dates(str(value), order)
    return (found[0][1], found[0][2]) if found else (None, False)


def norm_key(value):
    """Normalise an invoice number / party name for matching."""
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper()) or None


def norm_text(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def money(d):
    """Decimal -> JSON number (4dp max) or None."""
    if d is None:
        return None
    return float(round(Decimal(d), 4))
