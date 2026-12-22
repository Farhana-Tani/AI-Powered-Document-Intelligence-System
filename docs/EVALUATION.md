# DocIntel evaluation

The bundled results come from a seeded synthetic dataset in rules mode. The harness uses the FastAPI test client, SQLite, three document workers and two OCR workers. The model-assisted path is evaluated separately in [Verification](VERIFICATION.md).

## Results

The batch contained 145 documents with 277 labelled invoices. It took 24.0 s, averaging 362.8 documents per minute. Batch timing includes upload and waiting for the queue. Page and document processing times come from the worker.

| Metric | Result |
|---|---:|
| Completed or sent to review among 140 readable inputs | 100.0% |
| Failure rate on readable inputs | 0.0% |
| Expected failures on 5 damaged inputs | 100.0% |
| Accuracy across eight header fields | 98.2% |
| Review rate for ordinary documents, including poor scans | 15.7% |
| Search time over five sample queries, median / max | 52.1 / 130.9 ms |

## By document type

| Group | Files | Processed | Review | Header accuracy | Line F1 | Median ms | P95 ms | Flag recall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| digital pdf | 40 | 40 | 0 | 100.0% | 100.0% | 33 | 139 | n/a |
| digital pdf batch | 8 | 8 | 0 | 100.0% | 100.0% | 90 | 165 | n/a |
| scan image clean | 12 | 12 | 1 | 100.0% | 100.0% | 487 | 615 | n/a |
| scan image moderate | 12 | 12 | 5 | 100.0% | 60.6% | 1094 | 1340 | n/a |
| scan image poor | 12 | 12 | 11 | 62.5% | 10.2% | 2248 | 2407 | n/a |
| scan pdf | 8 | 8 | 0 | 100.0% | 100.0% | 847 | 935 | n/a |
| xlsx | 10 | 10 | 0 | 100.0% | 100.0% | 46 | 63 | n/a |
| csv | 6 | 6 | 0 | 100.0% | n/a | 34 | 57 | n/a |
| err total mismatch | 12 | 12 | 12 | 100.0% | 100.0% | 22 | 63 | 100.0% |
| err missing field | 8 | 8 | 8 | 100.0% | 100.0% | 12 | 13 | 100.0% |
| dup original | 6 | 6 | 0 | 100.0% | 100.0% | 18 | 23 | n/a |
| dup copy | 6 | 6 | 6 | 100.0% | 100.0% | 25 | 31 | 100.0% |
| corrupted | 5 | 0 | 0 | n/a | n/a | 0 | 0 | n/a |

## Field accuracy

| Field | All scored invoices | Poor scans |
|---|---:|---:|
| invoice_number | 98.4% | 66.7% |
| invoice_date | 99.2% | 83.3% |
| supplier_name | 98.1% | 58.3% |
| customer_name | 96.1% | 16.7% |
| subtotal | 98.1% | 58.3% |
| tax | 98.8% | 75.0% |
| total | 97.3% | 41.7% |
| currency | 100.0% | 100.0% |

## Large digital PDF

Status **completed**. The 1000-page digital PDF (0.79 MB) yielded 500 of 500 expected invoices in 2.0 s (497.0 pages/s). Both number and total were correct for 100.0% of expected invoices. This exercise does not measure OCR throughput.

## Scoring and limits

- The harness matches invoices by normalized number, with a single-invoice fallback. It compares text after normalization and accepts amounts within 0.01. Header accuracy excludes injected total and missing-field cases and damaged files. It includes the duplicate pairs. Failed documents are counted separately from field accuracy.
- Line F1 averages per-invoice matches on normalized description and rounded amount. It excludes summary-only inputs and does not score quantity or unit price. Flag recall counts how often each injected issue produced its expected validation code.
- A document can finish processing with wrong values. Review low-quality scans against the source. These measurements cover a small set of generated layouts. They cannot establish accuracy on real suppliers, unseen formats or live model output.

Raw data and reproduction commands are in [the README](../README.md).
