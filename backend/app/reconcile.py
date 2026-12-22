"""Cross-document verification (PDF<->PDF, PDF<->Excel, ...): same invoice number, compare the fields."""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from .models import Document, Invoice
from .utils import money, norm_key, norm_text

COMPARE = ["supplier_name", "customer_name", "invoice_date", "currency", "subtotal", "tax", "total"]


def _same(f, a, b):
    if a is None or b is None:
        return True  # a missing value is not a conflict (it is reported as missing elsewhere)
    if f in ("subtotal", "tax", "total"):
        return abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal("0.02")
    return norm_text(a) == norm_text(b)


def reconcile(session, document_ids=None):
    q = select(Invoice, Document).join(Document, Document.id == Invoice.document_id)
    if document_ids:
        q = q.where(Invoice.document_id.in_(document_ids))
    groups = defaultdict(list)
    for inv, doc in session.execute(q):
        if inv.invoice_key:
            groups[inv.invoice_key].append((inv, doc))
    matches, mismatches, only_in = 0, [], defaultdict(list)
    for key, recs in groups.items():
        docs = {d.id for _, d in recs}
        if len(docs) < 2:
            if document_ids and len(document_ids) > 1:
                inv, doc = recs[0]
                only_in[doc.id].append({"invoice_number": inv.invoice_number, "filename": doc.filename})
            continue
        diffs = []
        for f in COMPARE:
            vals = [(d.filename, getattr(i, f)) for i, d in recs]
            base = next((v for _, v in vals if v is not None), None)
            if any(not _same(f, base, v) for _, v in vals):
                diffs.append({"field": f, "values": [{"filename": n, "value": money(v) if f in ("subtotal", "tax", "total") else v}
                                                      for n, v in vals]})
        with_items = [(i, d) for i, d in recs if i.line_items]  # a summary sheet without lines is not a conflict
        if len({len(i.line_items) for i, _ in with_items}) > 1:
            diffs.append({"field": "line_item_count", "values": [{"filename": d.filename, "value": len(i.line_items)} for i, d in with_items]})
        if diffs:
            mismatches.append({"invoice_number": recs[0][0].invoice_number, "records": [
                {"invoice_id": i.id, "document_id": d.id, "filename": d.filename, "file_type": d.file_type} for i, d in recs],
                "differences": diffs})
        else:
            matches += 1
    return {"compared_invoice_numbers": matches + len(mismatches), "matching": matches, "mismatching": len(mismatches),
            "mismatches": mismatches, "only_in_one_document": dict(only_in)}
