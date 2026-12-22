"""Run the dataset through the real API + queue + DB and compute accuracy / speed / reliability metrics."""
import json
import statistics as st
import sys
import tempfile
import time
import warnings
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.utils import norm_key, norm_text  # noqa: E402
from eval.build_dataset import build  # noqa: E402

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


def same(f, exp, got):
    if exp is None or got is None:
        return exp is None and got is None
    if f in ("subtotal", "tax", "total"):
        return abs(Decimal(str(exp)) - Decimal(str(got))) <= Decimal("0.01")
    return norm_text(exp) == norm_text(got)


def line_f1(exp, got):
    e = [(norm_text(x["description"]), round(float(x["amount"]), 2)) for x in exp]
    g = [(norm_text(x.get("description")), round(float(x["amount"]), 2)) for x in got if x.get("amount") is not None]
    ge = list(g)
    tp = 0
    for x in e:
        if x in ge:
            ge.remove(x)
            tp += 1
    p, r = tp / len(g) if g else 0, tp / len(e) if e else 1
    return 2 * p * r / (p + r) if p + r else 0.0


def pct(a, b):
    return round(100 * a / b, 1) if b else None


def wait_all(c, ids, timeout=1800):
    t = time.time()
    pending = set(ids)
    out = {}
    while pending and time.time() - t < timeout:
        for i in list(pending):
            d = c.get(f"/api/documents/{i}").json()
            if d["status"] in ("completed", "needs_review", "failed"):
                out[i] = d
                pending.discard(i)
        time.sleep(0.3)
    return out


def main(out_md="../docs/EVALUATION.md", out_json="eval/results.json", stress_invoices=500):
    tmp = Path(tempfile.mkdtemp())
    ds = tmp / "ds"
    manifest = build(ds)
    s = Settings(data_dir=tmp / "data", database_url=f"sqlite:///{tmp/'eval.db'}", workers=3, rate_limit_per_minute=0,
                 api_keys=[], auth_required=False, max_upload_mb=200, ocr_workers=2)
    res = {}
    with TestClient(create_app(s)) as c:
        t0 = time.time()
        ids = {}
        for m in manifest:  # upload sequentially: duplicates must arrive after their original
            r = c.post("/api/documents", files=[("files", (m["file"], (ds / m["file"]).read_bytes()))]).json()
            if r["accepted"]:
                ids[m["file"]] = r["accepted"][0]["id"]
            else:
                m["rejected"] = r["rejected"][0]["reason"]
        done = wait_all(c, ids.values())
        wall = time.time() - t0
        by_kind = defaultdict(lambda: {"docs": 0, "ok": 0, "failed": 0, "ms": [], "pages": 0, "fields": defaultdict(lambda: [0, 0]), "lines": [], "flag_ok": 0, "flag_n": 0, "needs_review": 0})
        for m in manifest:
            k = by_kind[m["kind"]]
            k["docs"] += 1
            d = done.get(ids.get(m["file"]))
            if d is None:
                k["failed"] += 1
                continue
            k["ms"].append(d["processing_ms"] or 0)
            k["pages"] += d["page_count"]
            if d["status"] == "failed":
                k["failed"] += 1
                continue
            k["ok"] += 1
            invs = c.get(f"/api/documents/{d['id']}/results").json()["invoices"]
            if d["status"] == "needs_review":
                k["needs_review"] += 1
            by_key = {norm_key(i["invoice_number"]): i for i in invs if i["invoice_number"]}
            for exp in m["invoices"]:
                got = by_key.get(norm_key(exp["invoice_number"])) or (invs[0] if len(m["invoices"]) == 1 and len(invs) == 1 else None)
                for f in FIELDS:
                    k["fields"][f][1] += 1
                    if got and same(f, exp[f], got[f]):
                        k["fields"][f][0] += 1
                if m.get("has_lines", True):  # summary sheets/CSVs carry no line items, so they are excluded from this metric
                    k["lines"].append(line_f1(exp["line_items"], got["line_items"]) if got and got["line_items"] is not None else 0.0)
                if m["expect"] == "flag":
                    k["flag_n"] += 1
                    codes = {x["code"] for x in got["issues"]} if got else set()
                    if m["inject"] in codes:
                        k["flag_ok"] += 1
        # ---- aggregate
        rows = {}
        for kind, k in by_kind.items():
            tot_c = sum(v[0] for v in k["fields"].values())
            tot_n = sum(v[1] for v in k["fields"].values())
            rows[kind] = {"documents": k["docs"], "processed": k["ok"], "failed": k["failed"],
                          "field_accuracy_pct": pct(tot_c, tot_n), "per_field_pct": {f: pct(*v) for f, v in k["fields"].items()},
                          "line_item_f1_pct": round(100 * st.mean(k["lines"]), 1) if k["lines"] else None,
                          "median_ms": round(st.median(k["ms"])) if k["ms"] else None,
                          "p95_ms": round(sorted(k["ms"])[int(0.95 * (len(k["ms"]) - 1))]) if k["ms"] else None,
                          "needs_review_docs": k["needs_review"], "flag_recall_pct": pct(k["flag_ok"], k["flag_n"]) if k["flag_n"] else None}
        expected_ok = [m for m in manifest if m["expect"] != "fail"]
        proc_ok = sum(1 for m in expected_ok if done.get(ids.get(m["file"]), {}).get("status") in ("completed", "needs_review"))
        corrupt = [m for m in manifest if m["expect"] == "fail"]
        corrupt_ok = sum(1 for m in corrupt if done.get(ids.get(m["file"]), {}).get("status") == "failed")
        clean_kinds = ["digital_pdf", "digital_pdf_batch", "xlsx", "csv", "scan_pdf", "scan_image_clean", "scan_image_moderate", "scan_image_poor"]
        fp_n = sum(rows[k]["documents"] for k in clean_kinds)
        fp = sum(rows[k]["needs_review_docs"] for k in clean_kinds)
        all_fields = defaultdict(lambda: [0, 0])
        for kind, k in by_kind.items():
            if kind.startswith("err_") or kind == "corrupted":
                continue
            for f, v in k["fields"].items():
                all_fields[f][0] += v[0]
                all_fields[f][1] += v[1]
        unexpected = [{"file": m["file"], "error_kind": done[ids[m["file"]]]["error_kind"], "error": done[ids[m["file"]]]["error"],
                       "attempts": done[ids[m["file"]]]["attempts"]}
                      for m in manifest if m["expect"] != "fail" and done.get(ids.get(m["file"]), {}).get("status") == "failed"]
        res = {"unexpected_failures": unexpected, "files": len(manifest), "labelled_invoices": sum(len(m["invoices"]) for m in manifest), "wall_clock_s": round(wall, 1),
               "throughput_docs_per_min": round(60 * len(manifest) / wall, 1),
               "document_success_rate_pct": pct(proc_ok, len(expected_ok)), "document_failure_rate_pct": pct(len(expected_ok) - proc_ok, len(expected_ok)),
               "corrupted_files_failed_cleanly_pct": pct(corrupt_ok, len(corrupt)),
               "overall_field_accuracy_pct": pct(sum(v[0] for v in all_fields.values()), sum(v[1] for v in all_fields.values())),
               "overall_per_field_pct": {f: pct(*v) for f, v in all_fields.items()},
               "needs_review_rate_on_valid_docs_pct": pct(fp, fp_n), "by_kind": rows}
        dup = rows.get("dup_copy", {})
        # ---- stress: large PDF (2 pages per invoice)
        from tests import factories as F
        import random
        rng = random.Random(1)
        invs = [F.make_invoice(rng, number=f"ST-{i:05d}") for i in range(stress_invoices)]
        data = F.pdf_bytes(invs, pages_each=2)
        t1 = time.time()
        r = c.post("/api/documents", files=[("files", ("stress.pdf", data))]).json()
        did = r["accepted"][0]["id"]
        d = wait_all(c, [did], timeout=3600)[did]
        got = c.get(f"/api/documents/{did}/results").json()["invoices"]
        ok = sum(1 for g, e in zip(got, invs) if g["invoice_number"] == e["invoice_number"] and abs(g["total"] - float(e["total"])) < 0.01)
        res["stress_test"] = {"pages": d["page_count"], "size_mb": round(len(data) / 1e6, 2), "invoices_expected": len(invs),
                              "invoices_extracted": len(got), "invoice_number_and_total_correct_pct": pct(ok, len(invs)),
                              "status": d["status"], "total_s": round(d["processing_ms"] / 1000, 1), "pages_per_s": round(d["page_count"] / (d["processing_ms"] / 1000), 1)}
        # ---- search latency on the populated index
        lat = []
        for q in ["Northwind", "invoices from supplier Acme", "EV-0042", "cloud storage plan", "freight"]:
            for mode in ("keyword", "semantic", "hybrid"):
                t = time.perf_counter()
                c.get("/api/search", params={"q": q, "mode": mode})
                lat.append((time.perf_counter() - t) * 1000)
        res["search_latency_ms"] = {"median": round(st.median(lat), 1), "max": round(max(lat), 1)}
    Path(out_json).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return res


if __name__ == "__main__":
    main(stress_invoices=int(sys.argv[1]) if len(sys.argv) > 1 else 500)
