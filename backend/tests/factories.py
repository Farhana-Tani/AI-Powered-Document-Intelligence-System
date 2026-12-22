"""Synthetic business documents for tests and evaluation: digital PDFs, scanned images, spreadsheets."""
import io
import random
from datetime import date
from decimal import Decimal

import pymupdf
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

SUPPLIERS = ["Acme Industrial Supplies Ltd", "Northwind Traders", "Globex Corporation", "Initech Services", "Umbrella Logistics",
             "Stark Components Inc", "Wayne Packaging Co", "Hooli Cloud Services"]
CUSTOMERS = ["Contoso Limited", "Fabrikam Inc", "Tailspin Toys", "Wide World Importers", "Adventure Works", "Litware Group"]
ITEMS = ["Steel bracket", "Copper wire 50m", "Packing tape", "Hydraulic pump", "Safety gloves", "LED panel", "Consulting hours",
         "Cloud storage plan", "Freight charge", "Pallet wrap", "Server rack", "Cable ties"]
SYMBOL = {"USD": "$", "EUR": "€", "GBP": "£", "BDT": "", "INR": ""}


def make_invoice(rng: random.Random, n_items=None, currency=None, number=None, supplier=None, tax_rate=None, date_fmt=None):
    n_items = n_items or rng.randint(1, 5)
    cur = currency or rng.choice(["USD", "EUR", "GBP", "USD"])
    items = []
    for it in rng.sample(ITEMS, k=min(n_items, len(ITEMS))):
        q = rng.randint(1, 20)
        u = Decimal(rng.randint(150, 90000)) / 100
        items.append({"description": it, "quantity": Decimal(q), "unit_price": u, "amount": (Decimal(q) * u).quantize(Decimal("0.01"))})
    sub = sum(i["amount"] for i in items)
    rate = Decimal(str(tax_rate if tax_rate is not None else rng.choice([0, 5, 10, 15, 20])))
    tax = (sub * rate / 100).quantize(Decimal("0.01"))
    d = date(2024, rng.randint(1, 12), rng.randint(1, 28))
    return {"invoice_number": number or f"INV-{rng.randint(2024, 2025)}-{rng.randint(1000, 9999)}",
            "invoice_date": d.isoformat(), "supplier_name": supplier or rng.choice(SUPPLIERS),
            "customer_name": rng.choice(CUSTOMERS), "subtotal": sub, "tax": tax, "total": sub + tax, "currency": cur,
            "line_items": items, "tax_rate": rate, "date_fmt": date_fmt or rng.choice(["iso", "dmy", "long", "mon"])}


def fmt_date(iso, style):
    y, m, d = iso.split("-")
    mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(m) - 1]
    return {"iso": iso, "dmy": f"{d}/{m}/{y}", "long": f"{int(d)} {mon} {y}", "mon": f"{mon} {int(d)}, {y}"}[style]


def money(v, cur):
    return f"{SYMBOL.get(cur, '')}{v:,.2f}"


def draw_invoice(c: canvas.Canvas, inv, layout=0):
    W, H = A4
    cur = inv["currency"]
    c.setFont("Helvetica-Bold", 18)
    if layout == 0:
        c.drawString(50, H - 60, inv["supplier_name"])
        c.setFont("Helvetica", 12)
        c.drawString(50, H - 82, "TAX INVOICE")
        if "invoice_number" not in inv.get("omit", ()):
            c.drawString(50, H - 110, f"Invoice No: {inv['invoice_number']}")
        if "invoice_date" not in inv.get("omit", ()):
            c.drawString(50, H - 128, f"Invoice Date: {fmt_date(inv['invoice_date'], inv['date_fmt'])}")
        c.drawString(50, H - 146, "Due Date: 30 days")
        c.drawString(50, H - 180, "Bill To:")
        c.drawString(50, H - 196, inv["customer_name"])
        c.drawString(50, H - 212, "Currency: " + cur)
    else:
        c.drawString(50, H - 60, "INVOICE")
        c.setFont("Helvetica", 12)
        c.drawString(50, H - 90, f"From: {inv['supplier_name']}")
        c.drawString(50, H - 108, f"Customer: {inv['customer_name']}")
        c.drawString(50, H - 126, f"Invoice Number: {inv['invoice_number']}")
        c.drawString(50, H - 144, f"Date: {fmt_date(inv['invoice_date'], inv['date_fmt'])}")
        c.drawString(50, H - 162, f"Amounts in {cur}")
    y = H - 250
    c.setFont("Helvetica-Bold", 11)
    for x, t in [(50, "Description"), (300, "Qty"), (360, "Unit Price"), (460, "Amount")]:
        c.drawString(x, y, t)
    c.setFont("Helvetica", 11)
    for it in inv["line_items"]:
        y -= 20
        c.drawString(50, y, it["description"])
        c.drawRightString(325, y, f"{it['quantity']}")
        c.drawRightString(425, y, money(it["unit_price"], cur))
        c.drawRightString(520, y, money(it["amount"], cur))
    y -= 40
    for label, val in [("Subtotal", inv["subtotal"]), (f"Tax ({inv['tax_rate']}%)", inv["tax"]), ("Total", inv["total"])]:
        c.setFont("Helvetica-Bold" if label == "Total" else "Helvetica", 12)
        c.drawString(360, y, label)
        c.drawRightString(520, y, money(val, cur))
        y -= 20
    c.setFont("Helvetica", 9)
    c.drawString(50, 40, "Payment terms: 30 days. Thank you for your business.")


def pdf_bytes(invoices, layout=0, pages_each=1):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for inv in invoices:
        draw_invoice(c, inv, layout)
        c.showPage()
        for k in range(pages_each - 1):  # continuation pages (terms) repeating the invoice number
            c.setFont("Helvetica", 10)
            c.drawString(50, 800, f"Invoice No: {inv['invoice_number']} - page {k + 2}")
            c.drawString(50, 780, "General terms and conditions apply to all deliveries.")
            c.showPage()
    c.save()
    return buf.getvalue()


def rasterize(pdf: bytes, dpi=150, page=0) -> Image.Image:
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    pix = doc[page].get_pixmap(dpi=dpi)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def degrade(img: Image.Image, level: str, rng: random.Random) -> Image.Image:
    """level: clean | moderate | poor"""
    if level == "clean":
        return img
    import numpy as np
    if level == "moderate":
        img = img.rotate(rng.uniform(-1.5, 1.5), expand=True, fillcolor="white", resample=Image.BICUBIC)
        img = img.filter(ImageFilter.GaussianBlur(0.6))
        sigma, scale = 12, 0.8
    else:
        img = img.rotate(rng.uniform(-3, 3), expand=True, fillcolor="white", resample=Image.BICUBIC)
        img = img.filter(ImageFilter.GaussianBlur(1.1))
        sigma, scale = 28, 0.55
    img = img.resize((int(img.width * scale), int(img.height * scale)), Image.BILINEAR)
    arr = np.array(img).astype("float32")
    arr += np.random.default_rng(rng.randint(0, 10**6)).normal(0, sigma, arr.shape)
    return Image.fromarray(np.clip(arr, 0, 255).astype("uint8"))


def image_bytes(img, fmt="PNG"):
    b = io.BytesIO()
    img.convert("RGB").save(b, fmt, quality=70 if fmt == "JPEG" else None)
    return b.getvalue()


def scanned_pdf(inv, dpi=130):
    """A PDF containing only a picture (no text layer) -> forces the OCR path."""
    img = rasterize(pdf_bytes([inv]), dpi)
    buf = io.BytesIO()
    img.save(buf, "PDF")
    return buf.getvalue()


def invoices_xlsx(invoices, path, layout="line", sheets=1):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoices"
    if layout == "line":
        ws.append(["Invoice No", "Date", "Supplier", "Customer", "Currency", "Description", "Qty", "Unit Price", "Line Total", "Subtotal", "Tax", "Total"])
        for inv in invoices:
            for k, it in enumerate(inv["line_items"]):
                ws.append([inv["invoice_number"], date.fromisoformat(inv["invoice_date"]), inv["supplier_name"], inv["customer_name"],
                           inv["currency"], it["description"], float(it["quantity"]), float(it["unit_price"]), float(it["amount"]),
                           float(inv["subtotal"]), float(inv["tax"]), float(inv["total"])])
    else:
        ws.append(["Invoice Number", "Invoice Date", "Vendor", "Client", "Currency", "Net Amount", "VAT", "Grand Total"])
        for inv in invoices:
            ws.append([inv["invoice_number"], inv["invoice_date"], inv["supplier_name"], inv["customer_name"], inv["currency"],
                       float(inv["subtotal"]), float(inv["tax"]), float(inv["total"])])
    for k in range(sheets - 1):
        w2 = wb.create_sheet(f"Notes{k}")
        w2.append(["Remark"])
        w2.append(["not an invoice sheet"])
    wb.save(path)


def invoices_csv(invoices, path, delimiter=",", encoding="utf-8"):
    import csv
    with open(path, "w", newline="", encoding=encoding) as f:
        w = csv.writer(f, delimiter=delimiter)
        w.writerow(["Invoice Number", "Invoice Date", "Supplier", "Customer", "Currency", "Subtotal", "Tax", "Total"])
        for inv in invoices:
            w.writerow([inv["invoice_number"], inv["invoice_date"], inv["supplier_name"], inv["customer_name"], inv["currency"],
                        inv["subtotal"], inv["tax"], inv["total"]])
