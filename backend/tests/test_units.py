"""Unit tests: type detection, parsing helpers, rule extraction, segmentation, validation."""
from datetime import date
from decimal import Decimal

import pytest

from app.errors import UnsupportedFileError
from app.extraction import rules
from app.extraction.segmenter import segment_pages
from app.pipeline.detect import detect_file_type
from app.pipeline.layout import words_to_lines
from app.utils import find_dates, parse_amount, parse_date
from app.validation import needs_review, validate

D = Decimal


@pytest.mark.parametrize("raw,exp", [("$1,234.50", "1234.50"), ("1.234,50", "1234.50"), ("(12.00)", "-12.00"), ("€ 99", "99"),
                                      ("1,234", "1234"), ("12,5", "12.5"), ("1.234.567", "1234567"), (1500, "1500"), ("abc", None),
                                      ("", None), (None, None), ("12.3.4", None), ("1,2,3", None)])
def test_parse_amount(raw, exp):
    got = parse_amount(raw)
    assert (got is None) if exp is None else got == D(exp)


def test_dates():
    assert parse_date("2024-03-05") == ("2024-03-05", False)
    assert parse_date("25/12/2024") == ("2024-12-25", False)
    assert parse_date("03/04/2024", "DMY") == ("2024-04-03", True)   # ambiguous -> flagged
    assert parse_date("03/04/2024", "MDY") == ("2024-03-04", True)
    assert parse_date("5 Mar 2024")[0] == "2024-03-05"
    assert parse_date("March 5, 2024")[0] == "2024-03-05"
    assert parse_date("31/02/2024")[0] is None
    assert find_dates("no date here") == []


def test_detect_rejects_wrong_content(tmp_path):
    p = tmp_path / "fake.pdf"
    p.write_bytes(b"MZ\x90\x00 this is an exe")
    with pytest.raises(UnsupportedFileError):
        detect_file_type(p, "fake.pdf")
    p2 = tmp_path / "x.exe"
    p2.write_bytes(b"%PDF-1.4")
    with pytest.raises(UnsupportedFileError):
        detect_file_type(p2, "x.exe")
    p3 = tmp_path / "empty.csv"
    p3.write_bytes(b"")
    with pytest.raises(UnsupportedFileError):
        detect_file_type(p3, "empty.csv")


def test_words_to_lines_groups_columns():
    words = [(0, 0, 40, 10, "Widget"), (200, 1, 215, 11, "2"), (300, 0, 340, 10, "9.99"), (0, 30, 40, 40, "Total")]
    out = words_to_lines(words).splitlines()
    assert out[0] == "Widget  2  9.99" and out[1] == "Total"


SAMPLE = """Acme Industrial Supplies Ltd
TAX INVOICE
Invoice No: INV-2024-0042
Invoice Date: 5 Mar 2024
Due Date: 04/04/2024
Bill To:
Contoso Limited
Currency: USD
Description  Qty  Unit Price  Amount
Steel bracket  4  $12.50  $50.00
Copper wire 50m  2  $100.00  $200.00
Subtotal  $250.00
Tax (10%)  $25.00
Total  $275.00
Amount Due  $275.00
"""


def test_rules_extract_full_invoice():
    ex = rules.extract(SAMPLE)
    v = ex.values
    assert v["invoice_number"] == "INV-2024-0042"
    assert v["invoice_date"] == "2024-03-05"          # not the due date
    assert v["supplier_name"] == "Acme Industrial Supplies Ltd"
    assert v["customer_name"] == "Contoso Limited"
    assert (v["subtotal"], v["tax"], v["total"]) == (D("250.00"), D("25.00"), D("275.00"))  # 10% not read as tax
    assert v["currency"] == "USD"
    assert [(i["description"], i["quantity"], i["amount"]) for i in ex.line_items] == [
        ("Steel bracket", D(4), D("50.00")), ("Copper wire 50m", D(2), D("200.00"))]


def test_rules_never_invent_missing_values():
    ex = rules.extract("Some random memo\nNothing financial here at all")
    assert ex.values["invoice_number"] is None and ex.values["total"] is None
    assert ex.values["subtotal"] is None and ex.values["tax"] is None and ex.values["invoice_date"] is None
    assert ex.line_items == []


def test_rules_labelled_total_only():
    ex = rules.extract("Invoice #A-77\nVendor: Foo Ltd\nGrand Total: 1.234,50 EUR")
    assert ex.values["total"] == D("1234.50") and ex.values["currency"] == "EUR" and ex.values["subtotal"] is None


class P:
    def __init__(self, n, t): self.page_no, self.text = n, t


def test_segmenter_splits_by_invoice_number():
    pages = [P(1, "Invoice No: A-100\nfoo"), P(2, "terms\nInvoice No: A-100 page 2"), P(3, "Invoice No: A-101"), P(4, "no number"),
             P(5, "Invoice Number: B-9")]
    assert segment_pages(pages) == [(0, 1), (2, 3), (4, 4)]


# ------------------------------------------------------------------ validation
def base(**kw):
    v = dict(invoice_number="X1", invoice_date="2024-03-01", supplier_name="S", customer_name="C", subtotal=D("100"),
             tax=D("10"), total=D("110"), currency="USD")
    v.update(kw)
    return v


ITEMS = [{"description": "a", "quantity": 2, "unit_price": 25, "amount": 50}, {"description": "b", "quantity": 1, "unit_price": 50, "amount": 50}]


def codes(issues):
    return {(i.code, i.field) for i in issues}


def test_validation_clean_invoice_passes():
    iss = validate(base(), ITEMS, {}, today=date(2025, 1, 1))
    assert iss == [] and not needs_review(iss)


def test_validation_missing_fields():
    iss = validate(base(invoice_number=None, total=None, customer_name=None), ITEMS, {})
    c = codes(iss)
    assert ("MISSING_FIELD", "invoice_number") in c and ("MISSING_FIELD", "total") in c and ("MISSING_FIELD", "customer_name") in c
    assert needs_review(iss)


def test_validation_total_and_subtotal_mismatch():
    assert ("TOTAL_MISMATCH", "total") in codes(validate(base(total=D("120")), ITEMS, {}))
    assert ("SUBTOTAL_MISMATCH", "subtotal") in codes(validate(base(subtotal=D("90"), total=D("100")), ITEMS, {}))
    assert ("TOTAL_MISMATCH", "total") not in codes(validate(base(total=D("110.01")), ITEMS, {}))  # rounding tolerance


def test_validation_line_item_math_and_negatives():
    bad = [{"description": "a", "quantity": 2, "unit_price": 25, "amount": 60}]
    assert ("LINE_ITEM_MISMATCH", "line_items") in codes(validate(base(subtotal=D("60"), total=D("70")), bad, {}))
    assert ("INVALID_NUMBER", "total") in codes(validate(base(total=D("-5")), ITEMS, {}))
    neg_q = [{"description": "a", "quantity": -1, "unit_price": 5, "amount": -5}]
    assert ("INVALID_NUMBER", "line_items") in codes(validate(base(), neg_q, {}))


def test_validation_dates_currency_tax_rate():
    assert ("INVALID_DATE", "invoice_date") in codes(validate(base(invoice_date="2031-01-01"), ITEMS, {}, today=date(2025, 1, 1)))
    assert ("INVALID_DATE", "invoice_date") in codes(validate(base(invoice_date="1980-01-01"), ITEMS, {}))
    assert ("INVALID_DATE", "invoice_date") in codes(validate(base(invoice_date="2024-13-45"), ITEMS, {}))
    assert ("INVALID_CURRENCY", "currency") in codes(validate(base(currency="ZZZ"), ITEMS, {}))
    assert ("TAX_RATE_SUSPICIOUS", "tax") in codes(validate(base(tax=D("60"), total=D("160")), ITEMS, {}))


def test_validation_duplicates_and_low_confidence():
    dup = [{"id": "abcdef123456", "filename": "a.pdf", "total": D("110")}]
    assert ("DUPLICATE_INVOICE", "invoice_number") in codes(validate(base(), ITEMS, {}, duplicates=dup))
    dup2 = [{"id": "abcdef123456", "filename": "a.pdf", "total": D("999")}]
    assert ("CONFLICTING_DUPLICATE", "invoice_number") in codes(validate(base(), ITEMS, {}, duplicates=dup2))
    iss = validate(base(), ITEMS, {"supplier_name": {"confidence": 0.4}})
    assert ("LOW_CONFIDENCE", "supplier_name") in codes(iss) and needs_review(iss)
    assert needs_review(validate(base(), ITEMS, {}, ocr_low=True))


def test_validation_total_without_tax_is_reported():
    iss = validate(base(tax=None, total=D("120")), ITEMS, {})
    assert ("TOTAL_MISMATCH", "total") in codes(iss) and ("MISSING_FIELD", "tax") in codes(iss)


def test_line_items_survive_ocr_misread_qty_header():
    txt = "Description  aty  Unit Price  Amount\nPallet wrap  5  €486.40  €2,432.00\nFreight charge  20  €622.85  €12,457.00\nSubtotal  €14,889.00"
    items = rules.extract_line_items([l for l in txt.splitlines()])
    assert [(i["description"], i["quantity"], i["amount"]) for i in items] == [("Pallet wrap", D(5), D("2432.00")), ("Freight charge", D(20), D("12457.00"))]
    nohdr = rules.extract_line_items(["Description  Unit Price  Amount", "Pallet wrap  5  486.40  2432.00"])
    assert nohdr[0]["description"] == "Pallet wrap" and nohdr[0]["quantity"] == D(5)
