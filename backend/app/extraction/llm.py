"""LLM extraction with strict grounding: every value the model returns must be traceable to the source text,
otherwise it is discarded. This is the guard against invented values."""
import json
import re
import time
from decimal import Decimal
from difflib import SequenceMatcher

from ..utils import CURRENCY_CODES, NUM_TOKEN, SYMBOLS, find_dates, norm_text, parse_amount
from .prompts import SYSTEM_PROMPT, USER_TEMPLATE
from .types import FIELDS, Extraction

NUMERIC = {"subtotal", "tax", "total"}


class AnthropicClient:
    """Thin wrapper so tests can inject a fake with the same `complete()` method."""

    def __init__(self, api_key, model, timeout=60, max_retries=3):
        import anthropic
        self._c = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=0)
        self.model, self.max_retries = model, max_retries

    def complete(self, system: str, user: str) -> str:
        last = None
        for attempt in range(self.max_retries):
            try:
                r = self._c.messages.create(model=self.model, max_tokens=3000, temperature=0, system=system,
                                            messages=[{"role": "user", "content": user}])
                return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
            except Exception as e:  # rate limit / overload / network
                last = e
                time.sleep(min(2 ** attempt, 8))
        raise RuntimeError(f"LLM call failed after {self.max_retries} attempts: {last}")


def parse_json(raw: str):
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        a, b = raw.find("{"), raw.rfind("}")
        if a >= 0 and b > a:
            return json.loads(raw[a:b + 1])
        raise


class Grounder:
    def __init__(self, text, date_order="DMY"):
        self.text = text
        self.norm = norm_text(text)
        self.lines = [norm_text(l) for l in text.splitlines() if l.strip()]
        self.amounts = {parse_amount(t) for t in NUM_TOKEN.findall(text)} - {None}
        self.abs_amounts = {abs(a) for a in self.amounts}
        self.dates = {iso for _, iso, _ in find_dates(text, "DMY")} | {iso for _, iso, _ in find_dates(text, "MDY")}

    def number(self, v):
        d = parse_amount(v)
        return d is not None and any(abs(abs(d) - a) <= Decimal("0.005") for a in self.abs_amounts)

    def string(self, v):
        n = norm_text(v)
        if len(n) < 2:
            return False
        if n in self.norm:
            return True
        return any(SequenceMatcher(None, n, l).ratio() >= 0.9 or (len(n) > 6 and n in l) for l in self.lines)

    def date(self, v):
        return str(v) in self.dates

    def currency(self, v):
        v = str(v).upper()
        if re.search(rf"\b{v}\b", self.text.upper()):
            return True
        return any(sym in self.text and code == v for sym, (code, _) in SYMBOLS.items())


def extract_with_llm(text, client, s) -> Extraction:
    raw = client.complete(SYSTEM_PROMPT, USER_TEMPLATE.format(text=text[: s.llm_max_chars]))
    data = parse_json(raw)
    g = Grounder(text, s.date_order)
    ex = Extraction(method="llm")
    for f in FIELDS:
        item = data.get(f)
        if isinstance(item, dict):
            val, conf, ev = item.get("value"), item.get("confidence", 0.7), item.get("evidence")
        else:
            val, conf, ev = item, 0.7, None
        if val in (None, "", "null"):
            continue
        try:
            conf = max(0.0, min(1.0, float(conf)))
        except (TypeError, ValueError):
            conf = 0.5
        if f in NUMERIC:
            d = parse_amount(val)
            ok = d is not None and g.number(d)
            val = d
        elif f == "invoice_date":
            ok = g.date(val)
        elif f == "currency":
            val = str(val).upper()
            ok = val in CURRENCY_CODES and g.currency(val)
        else:
            val = str(val).strip()
            ok = g.string(val)
        if not ok:
            ex.warnings.append(f"UNGROUNDED:{f}")  # model value not found in source -> dropped
            continue
        ex.set(f, val, conf, "llm", ev)
    for it in data.get("line_items") or []:
        if not isinstance(it, dict):
            continue
        desc = it.get("description")
        amt = parse_amount(it.get("amount"))
        qty, unit = parse_amount(it.get("quantity")), parse_amount(it.get("unit_price"))
        if (desc and not g.string(desc)) or (amt is not None and not g.number(amt)):
            ex.warnings.append("UNGROUNDED:line_item")
            continue
        if qty is not None and not g.number(qty):
            qty = None
        if unit is not None and not g.number(unit):
            unit = None
        if desc or amt is not None:
            ex.line_items.append({"description": desc, "quantity": qty, "unit_price": unit, "amount": amt, "confidence": 0.85})
    return ex
