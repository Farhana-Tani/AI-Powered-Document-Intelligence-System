"""PDF, image/OCR and spreadsheet readers + AI extraction (with a fake LLM)."""
import io
import json
from decimal import Decimal

import pymupdf
import pytest
from PIL import Image

from app.config import Settings
from app.errors import CorruptedFileError, EncryptedFileError, LimitExceededError
from app.extraction.extractor import extract_invoice
from app.extraction.llm import extract_with_llm, parse_json
from app.extraction.sheet_mapper import map_sheet
from app.pipeline.images import read_image
from app.pipeline.pdfs import read_pdf
from app.pipeline.spreadsheets import read_spreadsheet
from tests import factories as F
from tests.conftest import needs_ocr


@pytest.fixture
def s(tmp_path):
    return Settings(data_dir=tmp_path, ocr_workers=2)


def test_digital_multipage_pdf(tmp_path, rng, s):
    invs = [F.make_invoice(rng) for _ in range(4)]
    p = tmp_path / "a.pdf"
    p.write_bytes(F.pdf_bytes(invs, pages_each=2))
    pages = read_pdf(p, s)
    assert len(pages) == 8 and all(pg.method == "digital" for pg in pages)
    assert invs[0]["invoice_number"] in pages[0].text and invs[3]["invoice_number"] in pages[6].text
    assert "Subtotal" in pages[0].text


@needs_ocr
def test_scanned_pdf_uses_ocr(tmp_path, rng, s):
    inv = F.make_invoice(rng)
    p = tmp_path / "scan.pdf"
    p.write_bytes(F.scanned_pdf(inv))
    pages = read_pdf(p, s)
    assert pages[0].method == "ocr" and pages[0].ocr_confidence > 70
    assert inv["invoice_number"] in pages[0].text


@needs_ocr
@pytest.mark.parametrize("fmt,ext", [("PNG", "png"), ("JPEG", "jpg"), ("TIFF", "tiff")])
def test_image_formats_ocr(tmp_path, rng, s, fmt, ext):
    inv = F.make_invoice(rng)
    p = tmp_path / f"i.{ext}"
    p.write_bytes(F.image_bytes(F.rasterize(F.pdf_bytes([inv]), 150), fmt))
    pages = read_image(p, s)
    assert inv["invoice_number"] in pages[0].text
    ex = extract_invoice(pages[0].text, s)
    assert ex.values["total"] == inv["total"]


@needs_ocr
def test_poor_quality_image_still_processed_and_flagged_by_confidence(tmp_path, rng, s):
    inv = F.make_invoice(rng)
    img = F.degrade(F.rasterize(F.pdf_bytes([inv]), 150), "poor", rng)
    p = tmp_path / "poor.png"
    p.write_bytes(F.image_bytes(img))
    pages = read_image(p, s)  # must not raise
    assert pages[0].method == "ocr" and pages[0].ocr_confidence is not None


@needs_ocr
def test_multiframe_tiff(tmp_path, rng, s):
    imgs = [F.rasterize(F.pdf_bytes([F.make_invoice(rng)]), 120) for _ in range(3)]
    p = tmp_path / "m.tiff"
    imgs[0].save(p, save_all=True, append_images=imgs[1:])
    assert len(read_image(p, s)) == 3


def test_corrupted_and_encrypted_files(tmp_path, rng, s):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4\n garbage garbage \x00\x01")
    with pytest.raises(CorruptedFileError):
        read_pdf(bad, s)
    badimg = tmp_path / "bad.png"
    badimg.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50)
    with pytest.raises(CorruptedFileError):
        read_image(badimg, s)
    doc = pymupdf.open(stream=F.pdf_bytes([F.make_invoice(rng)]), filetype="pdf")
    enc = tmp_path / "enc.pdf"
    doc.save(str(enc), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="o")
    with pytest.raises(EncryptedFileError):
        read_pdf(enc, s)


def test_pdf_page_limit(tmp_path, rng, s):
    p = tmp_path / "big.pdf"
    p.write_bytes(F.pdf_bytes([F.make_invoice(rng) for _ in range(3)]))
    s.max_pdf_pages = 2
    with pytest.raises(LimitExceededError):
        read_pdf(p, s)


# ------------------------------------------------------------------ spreadsheets
def test_xlsx_line_layout_multi_sheet(tmp_path, rng, s):
    invs = [F.make_invoice(rng, n_items=3) for _ in range(3)]
    p = tmp_path / "x.xlsx"
    F.invoices_xlsx(invs, p, "line", sheets=3)
    sheets = read_spreadsheet(p, "xlsx", s)
    assert len(sheets) == 3
    out = map_sheet(sheets[0])
    assert len(out) == 3
    assert out[0].values["invoice_number"] == invs[0]["invoice_number"]
    assert out[0].values["total"] == invs[0]["total"] and out[0].values["currency"] == invs[0]["currency"]
    assert len(out[0].line_items) == 3
    assert map_sheet(sheets[1]) == []  # notes sheets are ignored, not forced into invoices


def test_xlsx_summary_layout_with_synonyms(tmp_path, rng, s):
    invs = [F.make_invoice(rng) for _ in range(5)]
    p = tmp_path / "y.xlsx"
    F.invoices_xlsx(invs, p, "summary")
    out = map_sheet(read_spreadsheet(p, "xlsx", s)[0])
    assert [o.values["supplier_name"] for o in out] == [i["supplier_name"] for i in invs]
    assert out[2].values["subtotal"] == invs[2]["subtotal"] and out[2].values["tax"] == invs[2]["tax"]


@pytest.mark.parametrize("delim,enc", [(",", "utf-8"), (";", "utf-8-sig"), ("\t", "utf-8"), (",", "utf-16"), (",", "cp1252")])
def test_csv_delimiters_and_encodings(tmp_path, rng, s, delim, enc):
    invs = [F.make_invoice(rng, supplier="Café Müller GmbH" if enc == "cp1252" else None) for _ in range(3)]
    p = tmp_path / "c.csv"
    F.invoices_csv(invs, p, delim, enc)
    out = map_sheet(read_spreadsheet(p, "csv", s)[0])
    assert len(out) == 3 and out[1].values["total"] == invs[1]["total"]
    assert out[0].values["supplier_name"] == invs[0]["supplier_name"]


def test_xls_legacy_format(tmp_path, rng, s):
    import xlwt
    inv = F.make_invoice(rng)
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Sheet1")
    for c, h in enumerate(["Invoice Number", "Invoice Date", "Supplier", "Total"]):
        ws.write(0, c, h)
    for c, v in enumerate([inv["invoice_number"], inv["invoice_date"], inv["supplier_name"], float(inv["total"])]):
        ws.write(1, c, v)
    p = tmp_path / "old.xls"
    wb.save(str(p))
    out = map_sheet(read_spreadsheet(p, "xls", s)[0])
    assert out[0].values["invoice_number"] == inv["invoice_number"] and out[0].values["total"] == inv["total"]


def test_spreadsheet_corruption(tmp_path, s):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"PK\x03\x04 not really a zip")
    with pytest.raises(CorruptedFileError):
        read_spreadsheet(bad, "xlsx", s)
    empty = tmp_path / "e.csv"
    empty.write_text("\n\n")
    with pytest.raises(CorruptedFileError):
        read_spreadsheet(empty, "csv", s)


def test_sheet_missing_total_is_not_invented(tmp_path, s):
    p = tmp_path / "m.csv"
    p.write_text("Invoice Number,Supplier,Total\nA-1,Foo,\nA-2,Bar,50\n")
    out = map_sheet(read_spreadsheet(p, "csv", s)[0])
    assert out[0].values["total"] is None and out[1].values["total"] == Decimal("50")


# ------------------------------------------------------------------ LLM extraction (fake client)
class FakeLLM:
    def __init__(self, payload):
        self.payload, self.calls = payload, 0

    def complete(self, system, user):
        self.calls += 1
        return self.payload if isinstance(self.payload, str) else "```json\n" + json.dumps(self.payload) + "\n```"


TEXT = "Globex Corporation\nInvoice No: G-77\nDate: 2024-02-01\nBill To: Initech\nWidget  2  5.00  10.00\nSubtotal  10.00\nTax  1.00\nTotal  11.00\nUSD"


def f(v, c=0.9):
    return {"value": v, "confidence": c, "evidence": None}


def test_llm_values_must_be_grounded(s):
    payload = {"invoice_number": f("G-77"), "invoice_date": f("2024-02-01"), "supplier_name": f("Globex Corporation"),
               "customer_name": f("Totally Invented Ltd"), "subtotal": f(10.0), "tax": f(1.0), "total": f(99.99),
               "currency": f("USD"), "line_items": [{"description": "Widget", "quantity": 2, "unit_price": 5, "amount": 10},
                                                    {"description": "Ghost item", "quantity": 1, "unit_price": 3, "amount": 3}]}
    ex = extract_with_llm(TEXT, FakeLLM(payload), s)
    assert ex.values["customer_name"] is None and ex.values["total"] is None   # hallucinations dropped
    assert ex.values["invoice_number"] == "G-77" and ex.values["subtotal"] == Decimal("10.0")
    assert len(ex.line_items) == 1 and "UNGROUNDED:total" in ex.warnings and "UNGROUNDED:line_item" in ex.warnings


def test_llm_nulls_and_garbage(s):
    ex = extract_with_llm(TEXT, FakeLLM({k: f(None, 0) for k in ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]}), s)
    assert all(v is None for v in ex.values.values())
    with pytest.raises(Exception):
        extract_with_llm(TEXT, FakeLLM("sorry I cannot help"), s)
    assert parse_json('noise {"a": 1} trailing') == {"a": 1}


def test_hybrid_merge_flags_disagreement_and_degrades_on_llm_failure(s):
    s.extraction_mode, s.effective_mode = "llm", "llm"
    payload = {"invoice_number": f("G-77"), "total": f(10.0)}  # LLM picks the wrong amount (it is in the text) -> disagreement
    ex = extract_invoice(TEXT, s, FakeLLM(payload))
    assert ex.values["total"] == Decimal("10.0") and ex.meta["total"]["confidence"] < 0.6 and "DISAGREEMENT:total" in ex.warnings
    assert ex.meta["total"]["alternative"]["value"] == "11.00"

    class Boom:
        def complete(self, *a): raise RuntimeError("network down")
    ex2 = extract_invoice(TEXT, s, Boom())
    assert ex2.values["total"] == Decimal("11.00") and any(w.startswith("LLM_FAILED") for w in ex2.warnings)


def test_hybrid_skips_llm_when_rules_are_confident(s):
    s.extraction_mode = s.effective_mode = "hybrid"
    llm = FakeLLM({})
    from tests.test_units import SAMPLE
    extract_invoice(SAMPLE, s, llm)
    assert llm.calls == 1          # unlabelled letterhead supplier (conf 0.65) -> LLM consulted
    llm.calls = 0
    extract_invoice(SAMPLE.replace("Acme Industrial Supplies Ltd", "From: Acme Industrial Supplies Ltd"), s, llm)
    assert llm.calls == 0          # everything labelled and confident -> no LLM cost


def test_ocr_timeout_is_transient_not_corruption(tmp_path, rng, s, monkeypatch):
    """A stalled OCR engine must raise a retryable OcrError, never the permanent 'corrupted' error."""
    import app.pipeline.images as im
    from app.errors import OcrError

    def boom(*a, **k):
        raise OcrError("OCR timed out: Tesseract process timeout")
    monkeypatch.setattr(im, "ocr_image", boom)
    p = tmp_path / "x.png"
    p.write_bytes(F.image_bytes(F.rasterize(F.pdf_bytes([F.make_invoice(rng)]), 100)))
    with pytest.raises(OcrError) as e:
        im.read_image(p, s)
    assert e.value.permanent is False
