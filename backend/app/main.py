import hashlib
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select

from . import services
from .config import Settings
from .context import Context
from .errors import UnsupportedFileError, page_error
from .models import (Chunk, Correction, Document, DocumentPage, Invoice, ProcessingEvent)
from .orchestrator import _summary, _chunks
from .pipeline.detect import detect_file_type
from .reconcile import reconcile
from .search import search
from .security import RateLimiter, make_auth, sanitize_filename
from .serialize import doc_dict, inv_dict
from .utils import norm_key, parse_amount, parse_date

log = logging.getLogger("docintel")
EDITABLE = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


class LineItemIn(BaseModel):
    description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None


class InvoicePatch(BaseModel):
    invoice_number: str | None = None
    invoice_date: str | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: float | str | None = None
    tax: float | str | None = None
    total: float | str | None = None
    currency: str | None = None
    line_items: list[LineItemIn] | None = None
    user: str | None = None


class ReconcileIn(BaseModel):
    document_ids: list[str] | None = None


def create_app(settings: Settings | None = None, llm=None, embedder=None, start_workers=True) -> FastAPI:
    ctx = Context(settings, llm, embedder)
    s = ctx.settings
    auth = make_auth(s)
    limiter = RateLimiter(s.rate_limit_per_minute)

    @asynccontextmanager
    async def lifespan(app):
        if start_workers:
            ctx.queue.start()
        yield
        ctx.queue.shutdown()

    app = FastAPI(title="DocIntel – Document Intelligence API", version="1.0.0", lifespan=lifespan)
    app.state.ctx = ctx
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_methods=["*"], allow_headers=["*"])
    api = APIRouter(prefix="/api", dependencies=[Depends(auth)])

    def db():
        with ctx.Session() as session:
            yield session

    def get_doc(session, doc_id) -> Document:
        d = session.get(Document, doc_id)
        if not d:
            raise HTTPException(404, "Document not found")
        return d

    def get_inv(session, inv_id) -> Invoice:
        i = session.get(Invoice, inv_id)
        if not i:
            raise HTTPException(404, "Invoice not found")
        return i

    @app.get("/health")
    def health():
        return {"status": "ok", "queue_depth": ctx.queue.pending(), "extraction_mode": s.effective_mode,
                "embedding_backend": type(ctx.embedder).__name__}

    # ------------------------------------------------------------------ documents
    @api.post("/documents")
    async def upload(request: Request, files: list[UploadFile] = File(...), session=Depends(db)):
        if len(files) > s.max_files_per_request:
            raise HTTPException(413, f"At most {s.max_files_per_request} files per request")
        limiter.check(request.client.host if request.client else "unknown", len(files))
        accepted, rejected = [], []
        max_bytes = s.max_upload_mb * 1024 * 1024
        for f in files:
            name = sanitize_filename(f.filename)
            tmp = s.upload_dir / f"{uuid.uuid4().hex}.part"
            h, size = hashlib.sha256(), 0
            try:
                with open(tmp, "wb") as out:
                    while chunk := await f.read(1024 * 1024):
                        size += len(chunk)
                        if size > max_bytes:
                            raise UnsupportedFileError(f"File exceeds {s.max_upload_mb} MB")
                        h.update(chunk)
                        out.write(chunk)
                ftype = detect_file_type(tmp, name)
            except UnsupportedFileError as e:
                tmp.unlink(missing_ok=True)
                rejected.append({"filename": name, "reason": str(e)})
                continue
            final = s.upload_dir / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
            os.replace(tmp, final)
            dup = session.execute(select(Document.id).where(Document.sha256 == h.hexdigest()).limit(1)).scalar()
            d = Document(filename=name, stored_path=str(final), file_type=ftype, size_bytes=size, sha256=h.hexdigest())
            session.add(d)
            session.flush()
            session.add(ProcessingEvent(document_id=d.id, stage="upload", status="warning" if dup else "info",
                                        message="Uploaded" + (f"; identical file already exists ({dup[:8]})" if dup else "")))
            session.commit()
            ctx.queue.enqueue(d.id)
            accepted.append({**doc_dict(d), "duplicate_of": dup})
        return {"accepted": accepted, "rejected": rejected}

    @api.get("/documents")
    def list_documents(status: str | None = None, q: str | None = None, file_type: str | None = None,
                       limit: int = Query(50, le=500), offset: int = 0, session=Depends(db)):
        cond = []
        if status: cond.append(Document.status == status)
        if file_type: cond.append(Document.file_type == file_type)
        if q: cond.append(Document.filename.ilike(f"%{q}%"))
        total = session.execute(select(func.count()).select_from(Document).where(*cond)).scalar()
        rows = session.execute(select(Document).where(*cond).order_by(Document.created_at.desc()).limit(limit).offset(offset)).scalars()
        counts = dict(session.execute(select(Invoice.document_id, func.count()).group_by(Invoice.document_id)).all())
        items = [{**doc_dict(d), "invoice_count": counts.get(d.id, 0)} for d in rows]
        return {"items": items, "total": total}

    @api.get("/documents/{doc_id}")
    def get_document(doc_id: str, session=Depends(db)):
        d = get_doc(session, doc_id)
        return {**doc_dict(d, detail=True), "invoices": [inv_dict(i) for i in sorted(d.invoices, key=lambda x: x.segment_no)]}

    @api.get("/documents/{doc_id}/status")
    def get_status(doc_id: str, session=Depends(db)):
        d = get_doc(session, doc_id)
        return {k: doc_dict(d)[k] for k in ("id", "status", "stage", "progress", "error", "error_kind", "attempts")}

    @api.get("/documents/{doc_id}/results")
    def get_results(doc_id: str, session=Depends(db)):
        d = get_doc(session, doc_id)
        return {"document": doc_dict(d), "invoices": [inv_dict(i) for i in sorted(d.invoices, key=lambda x: x.segment_no)]}

    @api.get("/documents/{doc_id}/text")
    def get_text(doc_id: str, page: int | None = None, session=Depends(db)):
        get_doc(session, doc_id)
        q = select(DocumentPage).where(DocumentPage.document_id == doc_id).order_by(DocumentPage.page_no)
        if page:
            q = q.where(DocumentPage.page_no == page)
        return [{"page_no": p.page_no, "sheet_name": p.sheet_name, "method": p.method, "ocr_confidence": p.ocr_confidence,
                 "error": page_error(p.error), "text": p.text} for p in session.execute(q).scalars()]

    @api.get("/documents/{doc_id}/file")
    def download(doc_id: str, session=Depends(db)):
        d = get_doc(session, doc_id)
        p = Path(d.stored_path).resolve()
        if s.upload_dir.resolve() not in p.parents or not p.exists():
            raise HTTPException(404, "File not available")
        return FileResponse(p, filename=d.filename)

    def has_decisions(session, doc_id):
        return session.execute(
            select(Correction.id).join(Invoice, Correction.invoice_id == Invoice.id)
            .where(Invoice.document_id == doc_id).limit(1)
        ).first() is not None

    def _requeue(session, d: Document):
        d.status, d.stage, d.progress, d.attempts, d.error, d.error_kind = "queued", "queued", 0, 0, None, None
        session.add(ProcessingEvent(document_id=d.id, stage="reprocess", status="info", message="Reprocessing requested"))
        session.commit()
        ctx.queue.enqueue(d.id)

    @api.post("/documents/{doc_id}/reprocess")
    def reprocess(doc_id: str, session=Depends(db)):
        d = get_doc(session, doc_id)
        if d.status in ("queued", "processing"):
            raise HTTPException(409, "Document is already being processed")
        if has_decisions(session, d.id):
            raise HTTPException(409, "This document has corrections or approvals. Upload a separate copy to keep its history.")
        if not Path(d.stored_path).exists():
            raise HTTPException(410, "Original file no longer exists")
        _requeue(session, d)
        return doc_dict(d)

    @api.post("/documents/reprocess-failed")
    def reprocess_failed(session=Depends(db)):
        docs = session.execute(select(Document).where(Document.status == "failed")).scalars().all()
        ids, skipped = [], []
        for d in docs:
            if has_decisions(session, d.id):
                skipped.append(d.id)
                continue
            _requeue(session, d)
            ids.append(d.id)
        return {"requeued": len(ids), "ids": ids, "skipped": skipped}

    @api.delete("/documents/{doc_id}")
    def delete_document(doc_id: str, session=Depends(db)):
        d = get_doc(session, doc_id)
        Path(d.stored_path).unlink(missing_ok=True)
        session.delete(d)
        session.commit()
        return {"deleted": doc_id}

    # ------------------------------------------------------------------ invoices
    @api.get("/invoices")
    def list_invoices(supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
                      currency: str | None = None, date_from: str | None = None, date_to: str | None = None,
                      min_total: float | None = None, max_total: float | None = None, status: str | None = None,
                      needs_review: bool | None = None, file_type: str | None = None,
                      limit: int = Query(50, le=500), offset: int = 0, session=Depends(db)):
        from .search import _filters
        f = dict(supplier=supplier, customer=customer, invoice_number=invoice_number, currency=currency, date_from=date_from,
                 date_to=date_to, min_total=min_total, max_total=max_total, status=status, needs_review=needs_review, file_type=file_type)
        cond = _filters(f)
        base = select(Invoice).join(Document, Document.id == Invoice.document_id).where(*cond)
        total = session.execute(select(func.count()).select_from(base.subquery())).scalar()
        rows = session.execute(base.order_by(Invoice.created_at.desc()).limit(limit).offset(offset)).scalars().all()
        fn = {d: n for d, n in session.execute(select(Document.id, Document.filename)).all()}
        return {"total": total, "items": [{**inv_dict(i), "filename": fn.get(i.document_id)} for i in rows]}

    @api.get("/invoices/{inv_id}")
    def get_invoice(inv_id: str, session=Depends(db)):
        i = get_inv(session, inv_id)
        d = session.get(Document, i.document_id)
        return {**inv_dict(i), "filename": d.filename, "file_type": d.file_type,
                "corrections": [{"field": c.field, "old": c.old_value, "new": c.new_value, "user": c.user,
                                 "at": c.created_at.isoformat()} for c in i.corrections]}

    def _reindex(session, inv: Invoice):
        row = session.execute(select(Chunk).where(Chunk.invoice_id == inv.id, Chunk.kind == "summary")).scalars().first()
        text = _summary(inv)
        vec = ctx.embedder.embed([text])[0].astype("float32").tobytes()
        if row:
            row.text, row.embedding = text, vec
        else:
            session.add(Chunk(document_id=inv.document_id, invoice_id=inv.id, kind="summary", text=text, embedding=vec))

        session.execute(delete(Chunk).where(Chunk.invoice_id == inv.id, Chunk.kind == "items"))
        extra = "\n".join(f"{it.get('description') or ''} {it.get('amount')}" for it in (inv.line_items or [])[15:])
        for part in _chunks(extra):
            session.add(Chunk(document_id=inv.document_id, invoice_id=inv.id, kind="items", page_no=inv.page_start,
                              text=part, embedding=ctx.embedder.embed([part])[0].astype("float32").tobytes()))

    @api.patch("/invoices/{inv_id}")
    def correct_invoice(inv_id: str, body: InvoicePatch, session=Depends(db)):
        inv = get_inv(session, inv_id)
        if session.get(Document, inv.document_id).status in ("queued", "processing"):
            raise HTTPException(409, "Wait until processing has finished.")
        who = body.user or "api"
        sent = body.model_fields_set - {"user"}
        if not sent:
            raise HTTPException(422, "No fields supplied")
        changes = {}
        for f in sent:
            if f == "line_items":
                continue
            raw = getattr(body, f)
            if f in ("subtotal", "tax", "total"):
                val = None if raw in (None, "") else parse_amount(raw)
                if raw not in (None, "") and val is None:
                    raise HTTPException(422, f"'{f}' is not a valid number")
            elif f == "invoice_date":
                val = None
                if raw not in (None, ""):
                    val, _ = parse_date(raw, s.date_order)
                    if not val:
                        raise HTTPException(422, "invoice_date must be a valid date, e.g. 2024-03-31")
            elif f == "currency":
                val = raw.strip().upper() if raw else None
            else:
                val = raw.strip() if raw and raw.strip() else None
            changes[f] = val
        meta = dict(inv.field_meta or {})
        for f, val in changes.items():
            old = getattr(inv, f)
            if str(old) != str(val):
                session.add(Correction(invoice_id=inv.id, field=f, old_value=None if old is None else str(old),
                                       new_value=None if val is None else str(val), user=who))
            setattr(inv, f, val)
            meta[f] = {"confidence": 1.0, "source": "manual", "evidence": None}
        if "line_items" in sent:
            new_items = [{**li.model_dump(), "confidence": 1.0} for li in (body.line_items or [])]
            session.add(Correction(invoice_id=inv.id, field="line_items", old_value=str(len(inv.line_items or [])) + " items",
                                   new_value=str(len(new_items)) + " items", user=who))
            inv.line_items = new_items
        inv.field_meta = meta
        inv.invoice_key = norm_key(inv.invoice_number)
        issues = services.revalidate(session, inv, s)
        inv.status = "needs_review" if any(i.severity == "error" for i in issues) else "corrected"
        _reindex(session, inv)
        session.flush()
        services.refresh_document_status(session, session.get(Document, inv.document_id))
        session.commit()
        session.refresh(inv)
        return inv_dict(inv)

    @api.post("/invoices/{inv_id}/approve")
    def approve(inv_id: str, user: str | None = None, session=Depends(db)):
        inv = get_inv(session, inv_id)
        if session.get(Document, inv.document_id).status in ("queued", "processing"):
            raise HTTPException(409, "Wait until processing has finished.")
        session.add(Correction(invoice_id=inv.id, field="__approved__", old_value=inv.status, new_value="approved", user=user or "api"))
        inv.status = "approved"
        session.flush()
        services.refresh_document_status(session, session.get(Document, inv.document_id))
        session.commit()
        return inv_dict(inv)

    @api.get("/review-queue")
    def review_queue(limit: int = Query(100, le=500), session=Depends(db)):
        rows = session.execute(select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id)
                               .where(Invoice.status == "needs_review").order_by(Invoice.created_at.desc()).limit(limit)).all()
        return {"total": len(rows), "items": [{**inv_dict(i), "filename": fn} for i, fn in rows]}

    # ------------------------------------------------------------------ search / reconcile / stats
    @api.get("/search")
    def search_api(q: str = "", mode: str = Query("hybrid", pattern="^(keyword|semantic|hybrid)$"),
                   supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
                   currency: str | None = None, date_from: str | None = None, date_to: str | None = None,
                   min_total: float | None = None, max_total: float | None = None, status: str | None = None,
                   needs_review: bool | None = None, file_type: str | None = None,
                   limit: int = Query(20, le=100), offset: int = 0, session=Depends(db)):
        f = dict(supplier=supplier, customer=customer, invoice_number=invoice_number, currency=currency, date_from=date_from,
                 date_to=date_to, min_total=min_total, max_total=max_total, status=status, needs_review=needs_review, file_type=file_type)
        f = {k: v for k, v in f.items() if v is not None}
        return {"query": q, "mode": mode, "results": search(session, ctx.embedder, q, mode, f, limit, offset)}

    @api.post("/reconcile")
    def reconcile_api(body: ReconcileIn, session=Depends(db)):
        return reconcile(session, body.document_ids)

    @api.get("/stats")
    def stats(session=Depends(db)):
        by = dict(session.execute(select(Document.status, func.count()).group_by(Document.status)).all())
        finished = sum(by.get(k, 0) for k in ("completed", "needs_review", "failed"))
        ok = by.get("completed", 0) + by.get("needs_review", 0)
        avg_ms = session.execute(select(func.avg(Document.processing_ms)).where(Document.processing_ms.is_not(None))).scalar()
        inv_by = dict(session.execute(select(Invoice.status, func.count()).group_by(Invoice.status)).all())
        return {"documents": by, "invoices": inv_by, "queue_depth": ctx.queue.pending(),
                "success_rate": round(ok / finished, 4) if finished else None,
                "failure_rate": round(by.get("failed", 0) / finished, 4) if finished else None,
                "avg_processing_ms": round(avg_ms) if avg_ms else None}

    app.include_router(api)
    return app


def app_factory():  # `uvicorn app.main:app_factory --factory`
    logging.basicConfig(level=logging.INFO)
    return create_app()
