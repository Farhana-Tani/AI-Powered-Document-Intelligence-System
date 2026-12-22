"""Generate a labelled evaluation dataset (files + ground_truth.json). Deterministic for a given seed."""
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import factories as F  # noqa: E402


def gt(inv, **extra):
    return {"invoice_number": inv["invoice_number"], "invoice_date": inv["invoice_date"], "supplier_name": inv["supplier_name"],
            "customer_name": inv["customer_name"], "subtotal": float(inv["subtotal"]), "tax": float(inv["tax"]),
            "total": float(inv["total"]), "currency": inv["currency"],
            "line_items": [{"description": i["description"], "amount": float(i["amount"])} for i in inv["line_items"]], **extra}


def build(out: Path, seed=42):
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    manifest = []
    n = 0

    def add(name, data, kind, invoices, expect="ok", inject=None, quality=None):
        (out / name).write_bytes(data) if isinstance(data, bytes) else None
        manifest.append({"file": name, "kind": kind, "quality": quality, "expect": expect, "inject": inject, "invoices": invoices})

    def new(**kw):
        nonlocal n
        n += 1
        return F.make_invoice(rng, number=f"EV-{n:04d}", **kw)

    for i in range(40):                                    # digital PDFs, two layouts, mixed date formats/currencies
        inv = new()
        add(f"digital_{i:03d}.pdf", F.pdf_bytes([inv], layout=i % 2), "digital_pdf", [gt(inv)])
    for i in range(8):                                     # multi-invoice, multi-page PDFs
        invs = [new() for _ in range(rng.randint(3, 6))]
        add(f"batch_{i:03d}.pdf", F.pdf_bytes(invs, layout=i % 2, pages_each=2), "digital_pdf_batch", [gt(x) for x in invs])
    for q, cnt in (("clean", 12), ("moderate", 12), ("poor", 12)):   # scanned images
        for i in range(cnt):
            inv = new()
            img = F.degrade(F.rasterize(F.pdf_bytes([inv], layout=i % 2), 150), q, rng)
            fmt, ext = [("PNG", "png"), ("JPEG", "jpg"), ("TIFF", "tiff")][i % 3]
            add(f"scan_{q}_{i:03d}.{ext}", F.image_bytes(img, fmt), f"scan_image_{q}", [gt(inv)], quality=q)
    for i in range(8):                                     # scanned PDFs (image-only)
        inv = new()
        add(f"scanpdf_{i:03d}.pdf", F.scanned_pdf(inv), "scan_pdf", [gt(inv)], quality="clean")
    for i in range(6):                                     # Excel line-level, multi-sheet
        invs = [new() for _ in range(rng.randint(3, 8))]
        p = out / f"lines_{i:03d}.xlsx"
        F.invoices_xlsx(invs, p, "line", sheets=2)
        manifest.append({"file": p.name, "kind": "xlsx", "quality": None, "expect": "ok", "inject": None, "invoices": [gt(x) for x in invs]})
    for i in range(4):
        invs = [new() for _ in range(rng.randint(5, 12))]
        p = out / f"summary_{i:03d}.xlsx"
        F.invoices_xlsx(invs, p, "summary")
        manifest.append({"file": p.name, "kind": "xlsx", "quality": None, "expect": "ok", "inject": None, "has_lines": False, "invoices": [gt(x) for x in invs]})
    for i in range(6):
        invs = [new() for _ in range(rng.randint(5, 10))]
        p = out / f"summary_{i:03d}.csv"
        F.invoices_csv(invs, p, rng.choice([",", ";", "\t"]), rng.choice(["utf-8", "utf-8-sig", "cp1252"]))
        manifest.append({"file": p.name, "kind": "csv", "quality": None, "expect": "ok", "inject": None, "has_lines": False, "invoices": [gt(x) for x in invs]})
    # --- injected data errors (PDF): the document is internally inconsistent, validation must flag it
    for i in range(12):
        inv = new(tax_rate=10)
        truth = gt(inv)
        inv["total"] = inv["total"] + rng.choice([5, 17, 100])      # printed total is wrong; extraction should still read what is printed
        add(f"err_total_{i:03d}.pdf", F.pdf_bytes([inv]), "err_total_mismatch", [{**truth, "total": float(inv["total"])}], expect="flag", inject="TOTAL_MISMATCH")
    for i in range(8):
        inv = new()
        inv["omit"] = ["invoice_date"] if i % 2 else ["invoice_number"]
        truth = gt(inv)
        truth["invoice_date" if i % 2 else "invoice_number"] = None
        add(f"err_missing_{i:03d}.pdf", F.pdf_bytes([inv]), "err_missing_field", [truth], expect="flag", inject="MISSING_FIELD")
    for i in range(6):                                              # duplicates: same invoice in two files
        inv = new()
        add(f"dup_a_{i:03d}.pdf", F.pdf_bytes([inv]), "dup_original", [gt(inv)])
        add(f"dup_b_{i:03d}.pdf", F.pdf_bytes([inv], layout=1), "dup_copy", [gt(inv)], expect="flag", inject="DUPLICATE_INVOICE")
    # --- corrupted inputs: must fail cleanly (counted separately from the success rate)
    good = F.pdf_bytes([new()])
    for i, (nm, data) in enumerate([("corrupt_trunc.pdf", good[: len(good) // 3]), ("corrupt_garbage.pdf", b"%PDF-1.4 \x00\x01 junk" * 5),
                                    ("corrupt_img.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64), ("corrupt_zip.xlsx", b"PK\x03\x04 broken"),
                                    ("corrupt_xls.xls", b"\xd0\xcf\x11\xe0 broken")]):
        add(nm, data, "corrupted", [], expect="fail")
    (out / "ground_truth.json").write_text(json.dumps(manifest, indent=1))
    return manifest


if __name__ == "__main__":
    m = build(Path(sys.argv[1] if len(sys.argv) > 1 else "eval/dataset"))
    print(len(m), "files,", sum(len(x["invoices"]) for x in m), "labelled invoices")
