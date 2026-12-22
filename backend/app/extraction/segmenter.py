"""Split a multi-page document into per-invoice page ranges (a 1000-page PDF holds many invoices)."""
from .rules import find_invoice_number
from ..utils import norm_key


def segment_pages(pages):
    """pages: list of objects with .page_no and .text. Returns [(start_idx, end_idx_inclusive)]."""
    segs, cur_start, cur_key = [], None, None
    for i, p in enumerate(pages):
        val, conf, _ = find_invoice_number(p.text or "")
        key = norm_key(val) if val and conf >= 0.9 else None
        if cur_start is None:
            cur_start, cur_key = i, key
        elif key and cur_key is None:
            cur_key = key
        elif key and key != cur_key:
            segs.append((cur_start, i - 1))
            cur_start, cur_key = i, key
    if cur_start is not None:
        segs.append((cur_start, len(pages) - 1))
    return segs
