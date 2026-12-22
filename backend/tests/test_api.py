"""End-to-end API tests through the real queue/worker/DB, including failure scenarios."""
import io
import time

import pytest

from tests import factories as F
from tests.conftest import needs_ocr, upload, wait_done


def test_health_and_empty_state(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/documents").json() == {"items": [], "total": 0}
    assert client.get("/api/stats").json()["success_rate"] is None
    assert client.get("/api/documents/nope").status_code == 404
    assert client.get("/api/invoices/nope").status_code == 404


def test_digital_pdf_end_to_end(client, rng):
    inv = F.make_invoice(rng, tax_rate=10)
    r = upload(client, "inv.pdf", F.pdf_bytes([inv]))
    assert r["rejected"] == [] and r["accepted"][0]["status"] == "queued"
    doc_id = r["accepted"][0]["id"]
    assert wait_done(client, doc_id)["status"] == "completed"
    res = client.get(f"/api/documents/{doc_id}/results").json()
    i = res["invoices"][0]
    assert i["invoice_number"] == inv["invoice_number"] and i["supplier_name"] == inv["supplier_name"]
    assert i["total"] == float(inv["total"]) and i["subtotal"] == float(inv["subtotal"]) and i["currency"] == inv["currency"]
    assert len(i["line_items"]) == len(inv["line_items"]) and i["status"] == "ok" and all(x["severity"] == "warning" for x in i["issues"])
    d = client.get(f"/api/documents/{doc_id}").json()
    assert [e["stage"] for e in d["events"]][0] == "upload" and d["processing_ms"] is not None and d["text_method"] == "digital"
    assert client.get(f"/api/documents/{doc_id}/text").json()[0]["text"].count("\n") > 5
    assert client.get(f"/api/documents/{doc_id}/file").content[:4] == b"%PDF"


def test_multiple_files_and_background_progress(client, rng, tmp_path):
    invs = [F.make_invoice(rng) for _ in range(3)]
    p = tmp_path / "x.xlsx"
    F.invoices_xlsx(invs, p, "summary")
    files = [("files", ("a.pdf", F.pdf_bytes(invs[:1]), "application/pdf")), ("files", ("b.csv", b"Invoice Number,Total\nZ-1,5\n", "text/csv")),
             ("files", ("c.xlsx", p.read_bytes(), "application/octet-stream"))]
    r = client.post("/api/documents", files=files).json()
    assert len(r["accepted"]) == 3
    for d in r["accepted"]:
        wait_done(client, d["id"])
    listing = client.get("/api/documents").json()
    assert listing["total"] == 3 and sum(d["invoice_count"] for d in listing["items"]) == 1 + 1 + 3
    stats = client.get("/api/stats").json()
    assert stats["failure_rate"] == 0 and stats["avg_processing_ms"] is not None


def test_multi_invoice_pdf_is_segmented(client, rng):
    invs = [F.make_invoice(rng, number=f"S-{i}") for i in range(6)]
    r = upload(client, "batch.pdf", F.pdf_bytes(invs, pages_each=2))
    doc_id = r["accepted"][0]["id"]
    wait_done(client, doc_id)
    got = client.get(f"/api/documents/{doc_id}/results").json()["invoices"]
    assert [g["invoice_number"] for g in got] == [i["invoice_number"] for i in invs]
    assert [(g["page_start"], g["page_end"]) for g in got][:2] == [(1, 2), (3, 4)]


def test_validation_flags_and_manual_correction(client, rng):
    inv = F.make_invoice(rng, n_items=2, tax_rate=10)
    inv["total"] = inv["total"] + 50            # wrong total printed on the document
    doc_id = upload(client, "bad.pdf", F.pdf_bytes([inv]))["accepted"][0]["id"]
    assert wait_done(client, doc_id)["status"] == "needs_review"
    i = client.get(f"/api/documents/{doc_id}/results").json()["invoices"][0]
    assert any(x["code"] == "TOTAL_MISMATCH" for x in i["issues"]) and i["status"] == "needs_review"
    assert client.get("/api/review-queue").json()["total"] == 1
    # correct it
    r = client.patch(f"/api/invoices/{i['id']}", json={"total": float(inv["total"] - 50), "user": "alice"})
    assert r.status_code == 200
    fixed = r.json()
    assert fixed["status"] == "corrected" and not any(x["severity"] == "error" for x in fixed["issues"])
    assert fixed["field_meta"]["total"]["source"] == "manual"
    detail = client.get(f"/api/invoices/{i['id']}").json()
    assert detail["corrections"][0]["field"] == "total" and detail["corrections"][0]["user"] == "alice"
    assert client.get(f"/api/documents/{doc_id}/status").json()["status"] == "completed"
    assert client.get("/api/review-queue").json()["total"] == 0


def test_correction_validation_errors(client, rng):
    doc_id = upload(client, "a.pdf", F.pdf_bytes([F.make_invoice(rng)]))["accepted"][0]["id"]
    wait_done(client, doc_id)
    iid = client.get(f"/api/documents/{doc_id}/results").json()["invoices"][0]["id"]
    assert client.patch(f"/api/invoices/{iid}", json={"total": "abc"}).status_code == 422
    assert client.patch(f"/api/invoices/{iid}", json={"invoice_date": "not a date"}).status_code == 422
    assert client.patch(f"/api/invoices/{iid}", json={}).status_code == 422
    assert client.patch(f"/api/invoices/{iid}", json={"currency": "zzz"}).json()["issues"][0]["code"] == "INVALID_CURRENCY"
    assert client.post(f"/api/invoices/{iid}/approve").json()["status"] == "approved"


def test_duplicate_invoice_detection(client, rng):
    inv = F.make_invoice(rng, number="DUP-1", supplier="Acme Industrial Supplies Ltd")
    a = upload(client, "one.pdf", F.pdf_bytes([inv]))["accepted"][0]["id"]
    wait_done(client, a)
    b = upload(client, "two.pdf", F.pdf_bytes([inv], layout=1))["accepted"][0]
    wait_done(client, b["id"])
    second = client.get(f"/api/documents/{b['id']}/results").json()["invoices"][0]
    assert any(x["code"] == "DUPLICATE_INVOICE" for x in second["issues"]) and second["status"] == "needs_review"
    first = client.get(f"/api/documents/{a}/results").json()["invoices"][0]
    assert not any(x["code"] in ("DUPLICATE_INVOICE", "CONFLICTING_DUPLICATE") for x in first["issues"])


def test_search_keyword_semantic_and_filters(client, rng):
    a = F.make_invoice(rng, number="SRCH-1", supplier="Northwind Traders", currency="USD")
    b = F.make_invoice(rng, number="SRCH-2", supplier="Hooli Cloud Services", currency="EUR")
    for n, inv in (("a.pdf", a), ("b.pdf", b)):
        wait_done(client, upload(client, n, F.pdf_bytes([inv]))["accepted"][0]["id"])
    r = client.get("/api/search", params={"q": "northwind", "mode": "keyword"}).json()["results"]
    assert len(r) == 1 and r[0]["invoice"]["invoice_number"] == "SRCH-1"
    r = client.get("/api/search", params={"q": "vendor Hooli Cloud Services", "mode": "hybrid"}).json()["results"]   # 'vendor' ~ 'supplier'
    assert r and r[0]["invoice"]["invoice_number"] == "SRCH-2"
    r = client.get("/api/search", params={"q": "Hooli Cloud Services", "mode": "semantic"}).json()["results"]
    assert r and r[0]["invoice"]["invoice_number"] == "SRCH-2"
    r = client.get("/api/search", params={"q": "invoice", "currency": "EUR"}).json()["results"]
    assert {x["invoice"]["invoice_number"] for x in r} == {"SRCH-2"}
    r = client.get("/api/search", params={"supplier": "north"}).json()["results"]
    assert len(r) == 1 and r[0]["match"] == "filter"
    r = client.get("/api/search", params={"min_total": float(a["total"]) + 0.01, "max_total": 1e9, "q": ""}).json()["results"]
    assert all(x["invoice"]["total"] > float(a["total"]) for x in r)
    assert client.get("/api/search", params={"q": "x", "mode": "bogus"}).status_code == 422
    assert client.get("/api/search", params={"q": "zzzzqqqq", "mode": "keyword"}).json()["results"] == []
    inv = client.get("/api/invoices", params={"supplier": "hooli"}).json()
    assert inv["total"] == 1


def test_reconcile_pdf_vs_excel(client, rng, tmp_path):
    invs = [F.make_invoice(rng, number=f"R-{i}") for i in range(3)]
    pdf_id = upload(client, "r.pdf", F.pdf_bytes(invs))["accepted"][0]["id"]
    wb = [dict(i) for i in invs]
    wb[1]["total"] = wb[1]["total"] + 7        # spreadsheet disagrees on one invoice
    p = tmp_path / "r.xlsx"
    F.invoices_xlsx(wb, p, "summary")
    xl_id = upload(client, "r.xlsx", p.read_bytes())["accepted"][0]["id"]
    wait_done(client, pdf_id), wait_done(client, xl_id)
    rep = client.post("/api/reconcile", json={"document_ids": [pdf_id, xl_id]}).json()
    assert rep["compared_invoice_numbers"] == 3 and rep["matching"] == 2 and rep["mismatching"] == 1
    assert rep["mismatches"][0]["invoice_number"] == "R-1" and rep["mismatches"][0]["differences"][0]["field"] == "total"


# ------------------------------------------------------------------ failure scenarios
def test_rejects_bad_uploads_without_failing_good_ones(client, rng):
    files = [("files", ("ok.pdf", F.pdf_bytes([F.make_invoice(rng)]), "application/pdf")),
             ("files", ("virus.exe", b"MZ\x90\x00", "application/octet-stream")),
             ("files", ("fake.pdf", b"this is not a pdf at all", "application/pdf")),
             ("files", ("empty.csv", b"", "text/csv")),
             ("files", ("../../etc/passwd.csv", b"a,b\n1,2\n", "text/csv"))]
    r = client.post("/api/documents", files=files).json()
    assert [a["filename"] for a in r["accepted"]] == ["ok.pdf", "passwd.csv"]     # path traversal neutralised
    assert {x["filename"] for x in r["rejected"]} == {"virus.exe", "fake.pdf", "empty.csv"}


def test_oversized_upload_rejected(client):
    r = client.post("/api/documents", files=[("files", ("big.csv", b"a,b\n" + b"1,2\n" * 2_000_000, "text/csv"))]).json()
    assert r["accepted"] == [] and "exceeds" in r["rejected"][0]["reason"]


def test_corrupted_file_fails_cleanly_and_can_be_reprocessed(client, rng, tmp_path):
    doc = upload(client, "broken.pdf", b"%PDF-1.4\n garbage \x00\x01\x02")["accepted"][0]["id"]
    st = wait_done(client, doc)
    assert st["status"] == "failed" and st["error_kind"] == "corrupted" and st["attempts"] == 1    # permanent -> no pointless retries
    assert client.get("/api/stats").json()["failure_rate"] == 1.0
    assert client.post(f"/api/documents/{doc}/reprocess").status_code == 200
    assert wait_done(client, doc)["status"] == "failed"
    assert client.post("/api/documents/reprocess-failed").json()["requeued"] == 1
    wait_done(client, doc)
    assert client.delete(f"/api/documents/{doc}").status_code == 200 and client.get(f"/api/documents/{doc}").status_code == 404


def test_transient_failure_is_retried_then_succeeds(make_client, rng, monkeypatch):
    import app.worker as w
    real, calls = w.process_document, {"n": 0}

    def flaky(ctx, doc_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary glitch")
        return real(ctx, doc_id)
    monkeypatch.setattr(w, "process_document", flaky)
    monkeypatch.setattr(w.threading, "Timer", lambda delay, fn: type("T", (), {"start": lambda self: fn()})())
    c = make_client()
    doc = upload(c, "a.pdf", F.pdf_bytes([F.make_invoice(rng)]))["accepted"][0]["id"]
    st = wait_done(c, doc)
    assert st["status"] == "completed" and st["attempts"] == 2
    ev = c.get(f"/api/documents/{doc}").json()["events"]
    assert any(e["status"] == "error" and "will retry" in e["message"] for e in ev)


def test_non_invoice_document_needs_review_not_failure(client):
    doc = upload(client, "memo.csv", b"Name,Colour\nBob,Red\n")["accepted"][0]["id"]
    st = wait_done(client, doc)
    assert st["status"] == "needs_review" and st["error_kind"] == "no_invoice_data"


def test_jobs_recovered_after_restart(settings, rng):
    from app.main import create_app
    from fastapi.testclient import TestClient
    app = create_app(settings, start_workers=False)      # API up, no workers: job stays queued ("crash")
    with TestClient(app) as c:
        doc = upload(c, "a.pdf", F.pdf_bytes([F.make_invoice(rng)]))["accepted"][0]["id"]
        assert c.get(f"/api/documents/{doc}/status").json()["status"] == "queued"
    app2 = create_app(settings)                           # "restart"
    with TestClient(app2) as c2:
        assert wait_done(c2, doc)["status"] == "completed"


def test_api_key_auth(make_client, settings):
    c = make_client(api_keys=["secret-key-123"], auth_required=True)
    assert c.get("/api/documents").status_code == 401
    assert c.get("/api/documents", headers={"X-API-Key": "wrong"}).status_code == 401
    assert c.get("/api/documents", headers={"X-API-Key": "secret-key-123"}).status_code == 200
    assert c.get("/health").status_code == 200


def test_rate_limit(make_client):
    c = make_client(rate_limit_per_minute=3)
    for _ in range(3):
        assert c.post("/api/documents", files=[("files", ("a.csv", b"Invoice Number,Total\nA,1\n", "text/csv"))]).status_code == 200
    assert c.post("/api/documents", files=[("files", ("a.csv", b"x,y\n", "text/csv"))]).status_code == 429


@needs_ocr
def test_scanned_image_end_to_end_with_poor_quality_flagged(client, rng):
    inv = F.make_invoice(rng, tax_rate=10)
    good = upload(client, "scan.png", F.image_bytes(F.rasterize(F.pdf_bytes([inv]), 150)))["accepted"][0]["id"]
    assert wait_done(client, good)["status"] in ("completed", "needs_review")
    g = client.get(f"/api/documents/{good}/results").json()["invoices"][0]
    assert g["invoice_number"] == inv["invoice_number"] and g["total"] == float(inv["total"])
    assert client.get(f"/api/documents/{good}").json()["text_method"] == "ocr"
    junk = F.degrade(F.rasterize(F.pdf_bytes([inv]), 150), "poor", rng)
    poor = upload(client, "poor.jpg", F.image_bytes(junk, "JPEG"))["accepted"][0]["id"]
    assert wait_done(client, poor)["status"] in ("completed", "needs_review", "failed")   # never hangs or crashes


def test_duplicate_detected_even_if_the_later_upload_finishes_first(settings, rng):
    """Regression: with parallel workers the copy can be processed before its original."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.orchestrator import process_document
    from sqlalchemy import select
    from app.models import Document
    app = create_app(settings, start_workers=False)
    inv = F.make_invoice(rng, number="RACE-1", supplier="Northwind Traders")
    with TestClient(app) as c:
        a = upload(c, "original.pdf", F.pdf_bytes([inv]))["accepted"][0]["id"]
        b = upload(c, "copy.pdf", F.pdf_bytes([inv], layout=1))["accepted"][0]["id"]
        ctx = app.state.ctx
        process_document(ctx, b)          # the LATER upload finishes first
        process_document(ctx, a)
        got_b = c.get(f"/api/documents/{b}").json()["invoices"][0]
        got_a = c.get(f"/api/documents/{a}").json()["invoices"][0]
        assert any(x["code"] == "DUPLICATE_INVOICE" for x in got_b["issues"]) and got_b["status"] == "needs_review"
        assert not any(x["code"] == "DUPLICATE_INVOICE" for x in got_a["issues"])
        with ctx.Session() as s:
            assert s.get(Document, b).status == "needs_review"
