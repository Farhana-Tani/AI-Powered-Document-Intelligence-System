"""Combine rule-based and LLM extraction. Disagreements lower confidence so a human reviews them."""
from ..utils import norm_text
from .llm import extract_with_llm
from .rules import extract as rules_extract
from .types import FIELDS, Extraction

KEY_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "total"]


def _same(f, a, b):
    if f in ("subtotal", "tax", "total"):
        return abs(a - b) <= 0.005
    return norm_text(a) == norm_text(b)


def merge(rule: Extraction, llm: Extraction) -> Extraction:
    out = Extraction(method="hybrid")
    out.warnings = list(llm.warnings)
    for f in FIELDS:
        rv, lv = rule.values.get(f), llm.values.get(f)
        if rv is not None and lv is not None:
            if _same(f, rv, lv):
                conf = min(0.99, max(rule.meta[f]["confidence"], llm.meta[f]["confidence"]) + 0.05)
                out.set(f, lv, conf, "llm+rule", llm.meta[f].get("evidence"))
            else:
                out.set(f, lv, 0.45, "llm", llm.meta[f].get("evidence"))
                out.meta[f]["alternative"] = {"value": str(rv), "source": "rule"}
                out.warnings.append(f"DISAGREEMENT:{f}")
        elif lv is not None:
            out.set(f, lv, llm.meta[f]["confidence"], "llm", llm.meta[f].get("evidence"))
        elif rv is not None:
            out.set(f, rv, rule.meta[f]["confidence"], "rule", rule.meta[f].get("evidence"))
    out.line_items = llm.line_items or rule.line_items
    return out


def needs_llm(ex: Extraction, low=0.8) -> bool:
    if any(ex.values.get(f) is None for f in KEY_FIELDS) or not ex.line_items:
        return True
    return any(ex.meta[f]["confidence"] < low for f in FIELDS if ex.values.get(f) is not None)


def extract_invoice(text: str, s, llm_client=None) -> Extraction:
    rule = rules_extract(text, s.date_order)
    mode = s.effective_mode if llm_client is not None else "rules"
    if mode == "rules" or llm_client is None:
        return rule
    if mode == "hybrid" and not needs_llm(rule):
        return rule
    try:
        llm = extract_with_llm(text, llm_client, s)
    except Exception as e:  # network, bad JSON -> degrade gracefully to rules, but say so
        rule.warnings.append(f"LLM_FAILED:{type(e).__name__}")
        return rule
    return merge(rule, llm)
