"""Persistence helpers shared by the pipeline and the API."""
from decimal import Decimal

from sqlalchemy import select

from . import validation
from .config import Settings
from .models import Document, Invoice, ValidationIssue
from .utils import norm_key


def line_items_json(items):
    out = []
    for it in items or []:
        out.append({k: (float(v) if isinstance(v, Decimal) else v) for k, v in it.items()})
    return out


def find_duplicates(session, inv: Invoice):
    """Earlier matching invoices. "Earlier" = upload time of the document, then position inside it, so the
    result does not depend on which background worker happens to finish first."""
    if not inv.invoice_key:
        return []
    me = session.get(Document, inv.document_id)
    q = select(Invoice, Document.filename, Document.created_at).join(Document, Document.id == Invoice.document_id).where(
        Invoice.invoice_key == inv.invoice_key, Invoice.id != inv.id)
    out = []
    for other, fname, ocreated in session.execute(q):
        same_supplier = (norm_key(other.supplier_name) == norm_key(inv.supplier_name)) or not (other.supplier_name and inv.supplier_name)
        if not same_supplier:
            continue
        if (ocreated, other.segment_no, other.id) < (me.created_at, inv.segment_no, inv.id):
            out.append({"id": other.id, "filename": fname, "total": other.total})
    return out


def revalidate(session, inv: Invoice, s: Settings, ocr_low=False):
    values = {"invoice_number": inv.invoice_number, "invoice_date": inv.invoice_date, "supplier_name": inv.supplier_name,
              "customer_name": inv.customer_name, "subtotal": inv.subtotal, "tax": inv.tax, "total": inv.total,
              "currency": inv.currency}
    issues = validation.validate(values, inv.line_items or [], inv.field_meta or {}, find_duplicates(session, inv),
                                 low_conf=s.low_confidence, ocr_low=ocr_low)
    inv.issues.clear()
    session.flush()
    for i in issues:
        inv.issues.append(ValidationIssue(code=i.code, severity=i.severity, field=i.field, message=i.message))
    return issues


def refresh_document_status(session, doc: Document):
    if doc.status in ("queued", "processing", "failed"):
        return
    invs = session.execute(select(Invoice.status).where(Invoice.document_id == doc.id)).scalars().all()
    doc.status = "needs_review" if (not invs or any(x == "needs_review" for x in invs)) else "completed"


def sync_duplicates(session, inv: Invoice):
    """Re-check only the duplicate flags of an invoice (used when an earlier-uploaded twin finishes later).
    Never touches invoices a human already corrected or approved."""
    if inv.status in ("corrected", "approved"):
        return
    for x in [x for x in inv.issues if x.code in ("DUPLICATE_INVOICE", "CONFLICTING_DUPLICATE")]:
        inv.issues.remove(x)
    new = validation.duplicate_issues(inv.total, find_duplicates(session, inv))
    for i in new:
        inv.issues.append(ValidationIssue(code=i.code, severity=i.severity, field=i.field, message=i.message))
    if new and inv.status == "ok":
        inv.status = "needs_review"
    session.flush()
    refresh_document_status(session, session.get(Document, inv.document_id))
