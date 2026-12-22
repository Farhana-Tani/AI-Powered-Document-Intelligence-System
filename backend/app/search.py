"""Keyword filtering + semantic (vector) search over chunks."""
import re
from .embeddings import HashingEmbedder, SYNONYMS
from .utils import norm_key

import numpy as np
from sqlalchemy import and_, func, or_, select

from .models import Chunk, Document, Invoice
from .serialize import inv_dict


def _filters(f: dict):
    c = []
    like = lambda col, v: col.icontains(v, autoescape=True)
    if f.get("supplier"): c.append(like(Invoice.supplier_name, f["supplier"]))
    if f.get("customer"): c.append(like(Invoice.customer_name, f["customer"]))
    if f.get("invoice_number"): c.append(like(Invoice.invoice_number, f["invoice_number"]))
    if f.get("currency"): c.append(Invoice.currency == f["currency"].upper())
    if f.get("date_from"): c.append(Invoice.invoice_date >= f["date_from"])
    if f.get("date_to"): c.append(Invoice.invoice_date <= f["date_to"])
    if f.get("min_total") is not None: c.append(Invoice.total >= f["min_total"])
    if f.get("max_total") is not None: c.append(Invoice.total <= f["max_total"])
    if f.get("status"): c.append(Invoice.status == f["status"])
    if f.get("needs_review") is True: c.append(Invoice.status == "needs_review")
    if f.get("needs_review") is False: c.append(Invoice.status != "needs_review")
    if f.get("file_type"): c.append(Document.file_type == f["file_type"])
    return c


def tokens(q):
    return [t for t in re.findall(r"[a-z0-9]+", q.lower()) if len(t) >= 2]


def search(session, embedder, q, mode="hybrid", filters=None, limit=20, offset=0):
    filters = filters or {}
    conds = _filters(filters)
    # Treat an explicit party prefix or a standalone invoice ID as a field lookup.
    # A user's ordinary text query continues to use the requested ranking mode.
    q = (q or "").strip()
    party = re.fullmatch(r"(?:(?:invoices? )?(?:from |for )?)?(vendor|supplier|seller|customer|client|buyer)[: ]+(.+)", q, re.I)
    code = re.fullmatch(r"(?:invoice(?: number| no\.?)?[: #]+)?([a-z]+[-/]\d+(?:[-/]\w+)*)", q, re.I)
    if party:
        field = Invoice.supplier_name if party[1].lower() in ("vendor", "supplier", "seller") else Invoice.customer_name
        conds.append(field.icontains(party[2].strip(), autoescape=True))
    if code:
        exact = Invoice.invoice_key == norm_key(code[1])
        if session.execute(select(Invoice.id).where(exact).limit(1)).first():
            conds.append(exact)
        else:
            code = None
    base = select(Invoice).join(Document, Document.id == Invoice.document_id)
    if conds:
        base = base.where(and_(*conds))
    if not q or not q.strip():  # pure filter query
        rows = session.execute(base.order_by(Invoice.created_at.desc()).limit(limit).offset(offset)).scalars().all()
        docs = {d.id: d for d in session.execute(select(Document).where(Document.id.in_({r.document_id for r in rows}))).scalars()}
        return [{"score": None, "match": "filter", "snippet": None, "filename": docs[r.document_id].filename,
                 "invoice": inv_dict(r, with_issues=False)} for r in rows]
    cq = select(Chunk.id, Chunk.invoice_id, Chunk.document_id, Chunk.text, Chunk.embedding)
    if conds:
        cq = cq.where(Chunk.invoice_id.in_(base.with_only_columns(Invoice.id)))
    # Older indexes can attach entire spreadsheet pages to the first invoice.
    # Suppress mixed snippets even when an old database is opened unchanged.
    shared = (select(Invoice.document_id).join(Document, Document.id == Invoice.document_id)
              .where(Document.file_type.in_(("csv", "xls", "xlsx")))
              .group_by(Invoice.document_id).having(func.count(Invoice.id) > 1))
    cq = cq.where(or_(Chunk.kind != "text", Chunk.document_id.not_in(shared),
                      Chunk.invoice_id.is_(None)))
    chunks = session.execute(cq).all()
    if not chunks:
        return []
    toks = tokens(q)
    kw = np.zeros(len(chunks), dtype="float32")
    sem = np.zeros(len(chunks), dtype="float32")
    if mode in ("keyword", "hybrid"):
        ql = q.lower().strip()
        for i, c in enumerate(chunks):
            low = c.text.lower()
            hit = sum(t in low for t in toks) / max(1, len(toks))
            kw[i] = min(1.0, hit + (0.3 if ql in low else 0.0))
    if mode in ("semantic", "hybrid"):
        qv = embedder.embed([q])[0]
        dim = qv.shape[0]
        mat = np.stack([np.frombuffer(c.embedding, dtype="float32") if c.embedding and len(c.embedding) == dim * 4
                        else np.zeros(dim, dtype="float32") for c in chunks])
        sem = mat @ qv
    scores = {"keyword": kw, "semantic": sem, "hybrid": 0.55 * sem + 0.45 * kw}[mode]
    # With hashing, a token collision alone is weak evidence. Require one
    # meaningful word or synonym. Do not impose this on neural embeddings.
    terms = {SYNONYMS.get(t, t) for t in toks}
    specific = terms - {"supplier", "customer", "from", "for", "invoice", "the", "and", "of", "to", "by"}
    check_terms = isinstance(embedder, HashingEmbedder) and mode != "keyword" and not (party or code)
    best: dict[str, tuple] = {}
    for i, c in enumerate(chunks):
        if mode == "keyword" and kw[i] == 0:
            continue
        if check_terms and (specific or terms):
            words = {SYNONYMS.get(w, w) for w in tokens(c.text)}
            if not words.intersection(specific or terms) and q.lower() not in c.text.lower():
                continue
        key = c.invoice_id or c.document_id
        if key not in best or scores[i] > best[key][0]:
            best[key] = (float(scores[i]), i)
    ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))
    ranked = [r for r in ranked if r[1][0] > (0.05 if mode != "keyword" else 0)][offset:offset + limit]
    out = []
    for key, (score, i) in ranked:
        c = chunks[i]
        inv = session.get(Invoice, c.invoice_id) if c.invoice_id else None
        doc = session.get(Document, c.document_id)
        m = "both" if kw[i] > 0 and sem[i] > 0.2 else ("keyword" if kw[i] > 0 else "semantic")
        out.append({"score": round(score, 4), "match": m, "snippet": c.text[:300], "filename": doc.filename if doc else None,
                    "document_id": c.document_id, "invoice": inv_dict(inv, with_issues=False) if inv else None})
    return out
