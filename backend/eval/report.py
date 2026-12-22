"""Create a Markdown report from eval.run_eval output using only recorded metrics."""
import json
import sys
from pathlib import Path


def report(run):
    kinds = run["by_kind"]
    stress = run["stress_test"]
    latency = run["search_latency_ms"]
    def pct(value):
        return "n/a" if value is None else f"{value}%"
    bad = kinds["corrupted"]
    eligible = run["files"] - bad["documents"]
    lines = [
        "# DocIntel evaluation", "",
        "The bundled results come from a seeded synthetic dataset in rules mode. The harness uses the FastAPI test client, SQLite, three document workers and two OCR workers. The model-assisted path is evaluated separately in [Verification](VERIFICATION.md).", "",
        "## Results", "",
        f"The batch contained {run['files']} documents with {run['labelled_invoices']} labelled invoices. "
        f"It took {run['wall_clock_s']} s, averaging {run['throughput_docs_per_min']} documents per minute. "
        "Batch timing includes upload and waiting for the queue. Page and document processing times come from the worker.", "",
        "| Metric | Result |", "|---|---:|",
        f"| Completed or sent to review among {eligible} readable inputs | {run['document_success_rate_pct']}% |",
        f"| Failure rate on readable inputs | {run['document_failure_rate_pct']}% |",
        f"| Expected failures on {bad['documents']} damaged inputs | {run['corrupted_files_failed_cleanly_pct']}% |",
        f"| Accuracy across eight header fields | {run['overall_field_accuracy_pct']}% |",
        f"| Review rate for ordinary documents, including poor scans | {run['needs_review_rate_on_valid_docs_pct']}% |",
        f"| Search time over five sample queries, median / max | {latency['median']} / {latency['max']} ms |",
        "", "## By document type", "",
        "| Group | Files | Processed | Review | Header accuracy | Line F1 | Median ms | P95 ms | Flag recall |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, row in kinds.items():
        lines.append(f"| {key.replace('_',' ')} | {row['documents']} | {row['processed']} | {row['needs_review_docs']} | "
                     f"{pct(row['field_accuracy_pct'])} | {pct(row['line_item_f1_pct'])} | {row['median_ms']} | "
                     f"{row['p95_ms']} | {pct(row['flag_recall_pct'])} |")
    lines += ["", "## Field accuracy", "", "| Field | All scored invoices | Poor scans |", "|---|---:|---:|"]
    for key, value in run["overall_per_field_pct"].items():
        lines.append(f"| {key} | {pct(value)} | {pct(kinds['scan_image_poor']['per_field_pct'][key])} |")
    lines += [
        "", "## Large digital PDF", "",
        f"Status **{stress['status']}**. The {stress['pages']}-page digital PDF ({stress['size_mb']} MB) yielded "
        f"{stress['invoices_extracted']} of {stress['invoices_expected']} expected invoices in {stress['total_s']} s "
        f"({stress['pages_per_s']} pages/s). Both number and total were correct for "
        f"{stress['invoice_number_and_total_correct_pct']}% of expected invoices. This exercise does not measure OCR throughput.",
        "", "## Scoring and limits", "",
        "- The harness matches invoices by normalized number, with a single-invoice fallback. It compares text after normalization and accepts amounts within 0.01. Header accuracy excludes injected total and missing-field cases and damaged files. It includes the duplicate pairs. Failed documents are counted separately from field accuracy.",
        "- Line F1 averages per-invoice matches on normalized description and rounded amount. It excludes summary-only inputs and does not score quantity or unit price. Flag recall counts how often each injected issue produced its expected validation code.",
        "- A document can finish processing with wrong values. Review low-quality scans against the source. These measurements cover a small set of generated layouts. They cannot establish accuracy on real suppliers, unseen formats or live model output.",
        "", "Raw data and reproduction commands are in [the README](../README.md).",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    source = Path(sys.argv[1] if len(sys.argv) > 1 else "eval/results.json")
    print(report(json.loads(source.read_text(encoding="utf-8"))))
