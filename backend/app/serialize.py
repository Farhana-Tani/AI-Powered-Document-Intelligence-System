from .models import Document, Invoice
from .errors import event_message, public_error
from .utils import money


def inv_dict(i: Invoice, with_issues=True):
    d = {
        "id": i.id, "document_id": i.document_id, "segment_no": i.segment_no,
        "page_start": i.page_start, "page_end": i.page_end,
        "invoice_number": i.invoice_number, "invoice_date": i.invoice_date,
        "supplier_name": i.supplier_name, "customer_name": i.customer_name,
        "subtotal": money(i.subtotal), "tax": money(i.tax), "total": money(i.total), "currency": i.currency,
        "line_items": i.line_items or [], "field_meta": i.field_meta or {},
        "overall_confidence": i.overall_confidence, "extraction_method": i.extraction_method,
        "status": i.status, "updated_at": i.updated_at.isoformat() if i.updated_at else None,
    }
    if with_issues:
        d["issues"] = [{"id": x.id, "code": x.code, "severity": x.severity, "field": x.field, "message": x.message}
                       for x in i.issues]
    return d


def doc_dict(d: Document, detail=False):
    out = {
        "id": d.id, "filename": d.filename, "file_type": d.file_type, "size_bytes": d.size_bytes,
        "status": d.status, "stage": d.stage, "progress": d.progress, "page_count": d.page_count,
        "text_method": d.text_method, "ocr_confidence": d.ocr_confidence, "error": public_error(d.error_kind, d.file_type) if d.error else None,
        "error_kind": d.error_kind, "attempts": d.attempts, "processing_ms": d.processing_ms,
        "created_at": d.created_at.isoformat(), "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }
    if detail:
        out["events"] = [{"stage": e.stage, "status": e.status, "message": event_message(e, d.file_type), "duration_ms": e.duration_ms,
                          "created_at": e.created_at.isoformat()} for e in d.events]
    return out
