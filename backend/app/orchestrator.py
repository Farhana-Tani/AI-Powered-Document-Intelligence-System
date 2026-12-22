"""The processing pipeline for one document: read -> OCR/parse -> segment -> extract -> validate -> index."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, select

from . import services
from .errors import page_error
from .extraction.extractor import extract_invoice
from .extraction.rules import extract as rules_extract
from .extraction.segmenter import segment_pages
from .extraction.sheet_mapper import map_sheet
from .extraction.types import Extraction
from .models import Chunk, Document, DocumentPage, Invoice, ProcessingEvent, ValidationIssue
from .pipeline.detect import detect_file_type
from .pipeline.images import read_image
from .pipeline.pdfs import PageResult, read_pdf
from .pipeline.spreadsheets import read_spreadsheet
from .utils import money, norm_key
from . import validation

CHUNK_CHARS = 1200
MAX_CHUNKS_PER_DOC = 6000


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Progress:
    """Short, separate transactions so the API can poll status while a long job runs."""

    def __init__(self, ctx, doc_id):
        self.ctx, self.doc_id = ctx, doc_id

    def stage(self, stage, pct, message=None, status="info", ms=None):
        with self.ctx.Session() as s:
            d = s.get(Document, self.doc_id)
            d.stage, d.progress = stage, int(pct)
            if message is not None:
                s.add(ProcessingEvent(document_id=self.doc_id, stage=stage, status=status, message=message, duration_ms=ms))
            s.commit()


def _chunks(text):
    text = text.strip()
    if not text:
        return []
    out, buf = [], ""
    for line in text.splitlines():
        if len(buf) + len(line) + 1 > CHUNK_CHARS and buf:
            out.append(buf)
            buf = ""
        buf += line + "\n"
    if buf.strip():
        out.append(buf)
    return out


def _summary(inv: Invoice) -> str:
    items = "; ".join(f"{(i.get('description') or '')} {i.get('amount') if i.get('amount') is not None else ''}"
                      for i in (inv.line_items or [])[:15])
    return (f"Invoice {inv.invoice_number or 'unknown'} from supplier {inv.supplier_name or 'unknown'} to customer "
            f"{inv.customer_name or 'unknown'} dated {inv.invoice_date or 'unknown'}. Subtotal {money(inv.subtotal)} tax "
            f"{money(inv.tax)} total {money(inv.total)} {inv.currency or ''}. Items: {items}")


def read_pages(ctx, doc, path, ftype, prog):
    s = ctx.settings
    cb = lambda d, n: prog.stage("reading" if ftype != "pdf" else "text_extraction", 5 + 45 * d / max(n, 1))
    if ftype == "pdf":
        return read_pdf(path, s, cb), None
    if ftype in ("png", "jpg", "tiff"):
        return read_image(path, s, cb), None
    sheets = read_spreadsheet(path, ftype, s)
    pages = [PageResult(i, sh.text[:200_000], "sheet", None, sheet_name=sh.name) for i, sh in enumerate(sheets, 1)]
    return pages, sheets


def process_document(ctx, doc_id):
    s = ctx.settings
    t0 = time.perf_counter()
    prog = Progress(ctx, doc_id)
    with ctx.Session() as session:
        doc = session.get(Document, doc_id)
        path, name = Path(doc.stored_path), doc.filename
    ftype = detect_file_type(path, name)
    prog.stage("reading", 5, f"Started ({ftype})")
    t = time.perf_counter()
    pages, sheets = read_pages(ctx, doc, path, ftype, prog)
    methods = {p.method for p in pages}
    ocr_confs = [p.ocr_confidence for p in pages if p.ocr_confidence is not None]
    failed = [p for p in pages if p.method == "failed"]
    text_method = "spreadsheet" if ftype in ("xlsx", "xls", "csv") else (
        "mixed" if len(methods - {"failed"}) > 1 else ("ocr" if "ocr" in methods else "digital"))
    msg = f"{len(pages)} page(s)/sheet(s) read via {text_method}"
    if failed:
        msg += f"; {len(failed)} could not be read"
    prog.stage("text_extraction", 52, msg, "warning" if failed else "info", int((time.perf_counter() - t) * 1000))

    # ---- extraction
    t = time.perf_counter()
    extractions: list[tuple[Extraction, int | None, int | None, float | None]] = []  # ex, p_start, p_end, ocr_conf
    if ctx.llm is not None:
        prog.stage("invoice_extraction", 55, "Text read. Extracting invoice fields.")
    if sheets is not None:
        for sh, pg in zip(sheets, pages):
            mapped = map_sheet(sh, s.date_order)
            if mapped:
                extractions += [(e, pg.page_no, pg.page_no, None) for e in mapped]
            elif len(sh.grid) <= 300 and rules_extract(sh.text, s.date_order).values["invoice_number"]:
                extractions.append((extract_invoice(sh.text, s, ctx.llm), pg.page_no, pg.page_no, None))
            else:
                prog.stage("extraction", 55, f"Sheet '{sh.name}' has no recognisable invoice data", "warning")
    else:
        segs = segment_pages(pages)
        jobs = []
        for a, b in segs:
            seg_pages = pages[a:b + 1]
            text = "\n".join(p.text for p in seg_pages if p.text)
            confs = [p.ocr_confidence for p in seg_pages if p.ocr_confidence is not None]
            if not text.strip():
                prog.stage("extraction", 55, f"Pages {a + 1}-{b + 1}: no text could be read", "warning")
                continue
            jobs.append((text, seg_pages[0].page_no, seg_pages[-1].page_no, sum(confs) / len(confs) if confs else None))
        workers = s.llm_concurrency if ctx.llm is not None else 1
        if workers > 1 and len(jobs) > 1:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                results = list(ex.map(lambda j: extract_invoice(j[0], s, ctx.llm), jobs))
        else:
            results = []
            last_pct = 55
            for job in jobs:
                results.append(extract_invoice(job[0], s, ctx.llm))
                pct = 55 + int(14 * len(results) / len(jobs))
                if ctx.llm is not None and pct > last_pct and len(results) < len(jobs):
                    prog.stage("invoice_extraction", pct)
                    last_pct = pct
        extractions = [(r, j[1], j[2], j[3]) for r, j in zip(results, jobs)]
    fallbacks = sum(any(w.startswith("LLM_FAILED:") for w in ex.warnings) for ex, *_ in extractions)
    if fallbacks:
        prog.stage("fallback", 69, f"Used rules after {fallbacks} unsuccessful model call(s).", "warning")
    prog.stage("extraction", 70, f"{len(extractions)} invoice(s) extracted", "info", int((time.perf_counter() - t) * 1000))

    # ---- persist pages, invoices, validation, chunks
    t = time.perf_counter()
    with ctx.persist_lock, ctx.Session() as session:
        doc = session.get(Document, doc_id)
        session.execute(delete(Chunk).where(Chunk.document_id == doc_id))
        session.execute(delete(Invoice).where(Invoice.document_id == doc_id))
        session.execute(delete(DocumentPage).where(DocumentPage.document_id == doc_id))
        session.add_all(DocumentPage(document_id=doc_id, page_no=p.page_no, sheet_name=p.sheet_name, text=p.text,
                                     method=p.method, ocr_confidence=p.ocr_confidence, error=page_error(p.error)) for p in pages)
        base = _now()
        invoices = []
        for n, (ex, p0, p1, oc) in enumerate(extractions):
            v = ex.values
            inv = Invoice(document_id=doc_id, segment_no=n, page_start=p0, page_end=p1,
                          invoice_number=v["invoice_number"], invoice_key=norm_key(v["invoice_number"]),
                          invoice_date=v["invoice_date"], supplier_name=v["supplier_name"], customer_name=v["customer_name"],
                          subtotal=v["subtotal"], tax=v["tax"], total=v["total"], currency=v["currency"],
                          line_items=services.line_items_json(ex.line_items), field_meta=ex.meta,
                          overall_confidence=ex.confidence(), extraction_method=ex.method,
                          created_at=base + timedelta(microseconds=n))
            session.add(inv)
            invoices.append((inv, ex, oc))
        session.flush()
        for inv, ex, oc in invoices:
            low_ocr = oc is not None and oc < s.low_ocr_confidence
            issues = services.revalidate(session, inv, s, ocr_low=low_ocr)
            for w in ex.warnings:
                if w.startswith("UNGROUNDED:"):
                    inv.issues.append(ValidationIssue(code="UNGROUNDED_VALUE", severity="warning", field=w.split(":")[1],
                                                      message="An AI-proposed value was not found in the document and was discarded"))
                    issues.append(validation.Issue("UNGROUNDED_VALUE", "warning", w.split(":")[1], ""))
            inv.status = "needs_review" if validation.needs_review(issues) else "ok"
        _index(ctx, session, doc_id, pages, invoices)
        session.flush()
        for inv, _, _ in invoices:  # a twin uploaded LATER may have been processed first: re-check it now
            if inv.invoice_key:
                twins = session.execute(select(Invoice).where(Invoice.invoice_key == inv.invoice_key, Invoice.id != inv.id,
                                                              Invoice.document_id != doc_id)).scalars().all()
                for o in twins:
                    services.sync_duplicates(session, o)
        doc = session.get(Document, doc_id)
        doc.page_count = len(pages)
        doc.text_method = text_method
        doc.ocr_confidence = round(sum(ocr_confs) / len(ocr_confs), 1) if ocr_confs else None
        n_review = sum(1 for i, _, _ in invoices if i.status == "needs_review")
        doc.status = "needs_review" if (n_review or not invoices) else "completed"
        doc.error = None if invoices else "No invoice data could be extracted from this document"
        doc.error_kind = None if invoices else "no_invoice_data"
        doc.stage, doc.progress = "done", 100
        doc.processing_ms = int((time.perf_counter() - t0) * 1000)
        session.add(ProcessingEvent(document_id=doc_id, stage="validation", status="info",
                                    message=f"{len(invoices)} invoice(s), {n_review} need review",
                                    duration_ms=int((time.perf_counter() - t) * 1000)))
        session.commit()


def _index(ctx, session, doc_id, pages, invoices):
    """Create searchable chunks + embeddings: one summary per invoice, plus the page text."""
    rows = []
    for inv, _, _ in invoices:
        rows.append(Chunk(document_id=doc_id, invoice_id=inv.id, kind="summary", page_no=inv.page_start, text=_summary(inv)))
    for inv, *_ in invoices:
        if len(inv.line_items or []) > 15:
            for line in _chunks("\n".join(f"{it.get('description') or ''} {it.get('amount')}" for it in inv.line_items[15:])):
                rows.append(Chunk(document_id=doc_id, invoice_id=inv.id, kind="items", page_no=inv.page_start, text=line))
    for p in pages:
        if not p.text:
            continue
        owners = [i.id for i, _, _ in invoices if i.page_start is not None
                  and i.page_start <= p.page_no <= (i.page_end or i.page_start)]
        # A multi-invoice sheet has no single owner. Keep its text in the page
        # table, and rely on the individual invoice summaries for search.
        if len(owners) > 1:
            continue
        owner = owners[0] if owners else None
        for c in _chunks(p.text):
            rows.append(Chunk(document_id=doc_id, invoice_id=owner, kind="text", page_no=p.page_no, text=c))
            if len(rows) >= MAX_CHUNKS_PER_DOC:
                break
    for i in range(0, len(rows), 256):
        batch = rows[i:i + 256]
        vecs = ctx.embedder.embed([r.text for r in batch])
        for r, v in zip(batch, vecs):
            r.embedding = v.astype("float32").tobytes()
    session.add_all(rows)
