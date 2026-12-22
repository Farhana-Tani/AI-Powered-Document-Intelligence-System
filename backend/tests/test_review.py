"""Regression tests for the review workflow and document search."""
from types import SimpleNamespace

from sqlalchemy import select
from PIL import Image

from app.models import Document, ProcessingEvent
from tests import factories as F
from tests.conftest import upload, wait_done

CSV = (b"Invoice Number,Supplier,Customer,Total\n"
       b"AB-0098,First Shipping,Beta,43.25\n"
       b"AB-0099,Northwind Traders,Litware,20.50\n"
       b"AB-0100,First Shipping,Northwind Traders,12.99\n")


def put(client, name, content):
    doc = upload(client, name, content)["accepted"][0]["id"]
    wait_done(client, doc)
    return doc


def test_bad_pdf_retry_has_safe_messages(client):
    doc = put(client, "broken.pdf", b"%PDF-1.4\n broken")
    path = f"/api/documents/{doc}"
    assert client.post(path + "/reprocess").status_code == 200
    assert wait_done(client, doc)["status"] == "failed"
    for url in (path, path + "/results", path + "/status", "/api/documents"):
        r = client.get(url)
        assert "Cannot open this PDF" in r.text and "uploads" not in r.text
    events = client.get(path).json()["events"]
    assert [x["stage"] for x in events].count("error") == 2
    assert any(e["stage"] == "reprocess" for e in events)


def test_old_errors_are_hidden_when_read(client):
    doc = put(client, "bad.pdf", b"%PDF-1.4\n broken")
    with client.app.state.ctx.Session() as db:
        d = db.get(Document, doc)
        d.error = r"Cannot open PDF: C:\Users\demo\data\private.pdf"
        event = db.scalar(select(ProcessingEvent).where(ProcessingEvent.document_id == doc,
                                                       ProcessingEvent.stage == "error"))
        event.message = "Attempt 1: " + d.error
        db.commit()
    log = client.get(f"/api/documents/{doc}").text
    assert "private.pdf" not in log and "Users" not in log and "Attempt 1" in log


def test_multi_row_csv_never_labels_a_neighbours_snippet(client):
    put(client, "table.csv", CSV)
    results = client.get("/api/search", params={"q": "Litware", "mode": "keyword"}).json()["results"]
    assert [r["invoice"]["invoice_number"] for r in results] == ["AB-0099"]


def test_vendor_and_customer_queries_on_unrelated_rows(client):
    put(client, "table.csv", CSV)
    for role, expected in (("vendor", "AB-0099"), ("customer", "AB-0100")):
        q = role + " Northwind Traders"
        rows = client.get("/api/search", params={"q": q, "mode": "semantic"}).json()["results"]
        assert [r["invoice"]["invoice_number"] for r in rows] == [expected]
    assert not client.get("/api/search", params={"q": "vendor Unknown Company", "mode": "semantic"}).json()["results"]


def test_id_search_keeps_both_documents_and_excludes_shared_prefixes(client):
    for name in ["a.csv", "b.csv"]:
        put(client, name, CSV)
    rows = client.get("/api/search", params={"q": "AB-0098", "mode": "hybrid"}).json()["results"]
    assert {row["filename"] for row in rows} == {"a.csv", "b.csv"}
    assert [r["invoice"]["invoice_number"] for r in rows] == ["AB-0098"] * 2


def test_saved_corrections_are_safe_from_reprocess(client):
    doc = put(client, "table.csv", CSV)
    inv = client.get(f"/api/documents/{doc}").json()["invoices"][0]["id"]
    assert client.patch(f"/api/invoices/{inv}", json={"total": "50.11"}).is_success
    assert client.post(f"/api/documents/{doc}/reprocess").status_code == 409
    r = client.get(f"/api/invoices/{inv}").json()
    assert r["total"] == 50.11 and len(r["corrections"]) == 1


def test_approval_survives_reprocess_request(client):
    doc = put(client, "table.csv", CSV)
    inv = client.get(f"/api/documents/{doc}").json()["invoices"][0]["id"]
    assert client.post(f"/api/invoices/{inv}/approve").is_success
    assert client.post(f"/api/documents/{doc}/reprocess").status_code == 409
    assert client.get(f"/api/invoices/{inv}").json()["status"] == "approved"


def test_tiff_reads_distinct_frames(settings, tmp_path, monkeypatch):
    import app.pipeline.images as module
    frames = [Image.new("L", (32, 32), shade) for shade in (10, 50, 100)]
    p = tmp_path / "frames.tif"
    frames[0].save(p, save_all=True, append_images=frames[1:])
    monkeypatch.setattr(module, "ocr_image", lambda im, **opts: SimpleNamespace(
        text=str(im.getpixel((0, 0))), confidence=99.0))
    assert [p.text for p in module.read_image(p, settings)] == ["10", "50", "100"]


def test_model_outage_records_fallback(make_client, rng):
    class Offline:
        def complete(self, *args):
            raise RuntimeError("simulated")
    c = make_client(llm=Offline(), extraction_mode="hybrid")
    doc = put(c, "one.pdf", F.pdf_bytes([F.make_invoice(rng)]))
    detail = c.get(f"/api/documents/{doc}").json()
    assert detail["invoices"][0]["extraction_method"] == "rules"
    assert any(e["stage"] == "fallback" for e in detail["events"])
