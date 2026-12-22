# Architecture, design decisions and database schema

## System diagram

```mermaid
flowchart LR
  subgraph Browser
    UI[React UI<br/>upload · progress · review · search · cross-check]
  end
  UI -- REST/JSON --> API
  subgraph Backend[FastAPI process]
    API[REST API<br/>auth · limits · validation]
    Q[(Job queue<br/>documents.status = queued)]
    W[Worker threads]
    API -- enqueue --> Q --> W
  end
  W --> P1[PDF reader<br/>PyMuPDF text layer]
  W --> P2[Image reader<br/>Pillow prep + Tesseract]
  W --> P3[Spreadsheet reader<br/>openpyxl / xlrd / csv]
  P1 -- pages with no text --> P2
  P1 & P2 & P3 --> SEG[Segmenter<br/>1 document → N invoices]
  SEG --> EX[Extraction<br/>rules ⟷ LLM, grounding check]
  EX --> VAL[Validation rules<br/>+ duplicate check]
  VAL --> IDX[Chunking + embeddings]
  VAL & IDX --> DB[(SQL database<br/>SQLite / PostgreSQL)]
  API <--> DB
  LLM[(Local Ollama or hosted API<br/>optional)] -. only when rules are unsure .- EX
  FS[(Original files<br/>uuid names, outside web root)] --- API
```

## Request / processing flow

1. `POST /api/documents` streams each file to disk (size-capped), checks the real content type (magic bytes, not just the extension), stores it under a random name and creates a `documents` row with `status=queued`. Rejected files are reported per file and never block the others.
2. A worker atomically claims the row (`UPDATE … WHERE status='queued'`), so several workers or API processes can share one database. Interrupted jobs are re-queued on start-up.
3. **Read**: digital PDF pages use the text layer (word boxes are rebuilt into lines so table rows stay together). Pages with almost no text, and all images, go to OCR (grayscale → upscale → autocontrast; if mean word confidence < 70, a second pass with denoise + Otsu binarisation + deskew; best result kept). Spreadsheets: every sheet read, header row auto-detected, synonyms mapped to fields.
4. **Segment**: a 1000-page PDF contains many invoices; pages are grouped by the invoice number they carry (continuation pages without one stay with the previous invoice).
5. **Extract**: rules first. In `hybrid` mode the LLM is called only when a key field is missing or confidence is under 0.8. Every LLM value must be found in the source text or it is dropped (see *Not inventing values*).
6. **Validate** and persist; low-confidence / failed-rule invoices are marked `needs_review`.
7. **Index** each invoice summary and any extra line-item chunks. Keep source text separate when several invoices share a sheet so one row cannot stand in for a different invoice.
8. Progress (`stage`, `progress`) is written in short separate transactions so the UI can poll `GET /documents/{id}/status`.

The worker records permanent failures such as damaged or encrypted PDFs immediately. It retries eligible transient failures up to `MAX_ATTEMPTS` with backoff. A failed model call falls back to rules and records an event. The UI shows a separate extraction stage with elapsed time, and the API hides raw exception paths in failure messages.

Manual reprocessing clears the attempt counter and retains processing events. A document with manual corrections or approvals returns HTTP 409 on a single reprocess request and is skipped in bulk. Upload a separate copy if a fresh extraction is needed.

The optional `backend/local_ai.py` entry point injects an Ollama client on loopback with a JSON schema and one model call at a time. Its SQLite database lives under `backend/data/ollama`. It uses the same field validation as the hosted client.

## Not inventing values

* Every extractor returns `null` for what it cannot find; nothing is computed from other fields (a missing total stays missing and is flagged).
* The LLM prompt forbids calculating/inferring and asks for a verbatim evidence snippet.
* **Grounding check** (`extraction/llm.py`): numbers must equal a number that occurs in the text, dates must match a date in the text, names must appear (fuzzy ≥ 0.9) on some line. Failing values are discarded and an `UNGROUNDED_VALUE` warning is stored.
* When rules and LLM disagree, the field's confidence drops to 0.45 and the other reading is stored (`alternative`) so a reviewer sees both.
* Each field keeps `confidence`, `source` (rule / llm / llm+rule / sheet / manual) and `evidence`.

## Validation rules (`app/validation.py`)

| Code                                              | Severity                                                                                                            | Rule                                                                                        |
| ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| MISSING_FIELD                                     | error: invoice_number, invoice_date, supplier_name, total · warning: customer, currency, subtotal, tax, line items | required data absent                                                                        |
| INVALID_NUMBER                                    | error / warning                                                                                                     | negative amounts or quantity ≤ 0; zero total                                               |
| INVALID_DATE                                      | error / warning                                                                                                     | unparseable, before 1990, or in the future                                                  |
| INVALID_CURRENCY                                  | error                                                                                                               | not an ISO-4217 code                                                                        |
| LINE_ITEM_MISMATCH                                | error                                                                                                               | qty × unit price ≠ amount (tolerance max(0.02, 0.005 × qty))                             |
| SUBTOTAL_MISMATCH                                 | error                                                                                                               | Σ line amounts ≠ subtotal (tolerance max(0.02, 0.005 × lines))                           |
| TOTAL_MISMATCH                                    | error                                                                                                               | subtotal (or Σ lines) + tax ≠ total (tolerance 0.02)                                      |
| TAX_RATE_SUSPICIOUS                               | warning                                                                                                             | tax > 35% of subtotal                                                                       |
| DUPLICATE_INVOICE / CONFLICTING_DUPLICATE         | error                                                                                                               | same normalised invoice number + supplier already recorded earlier (same / different total) |
| LOW_CONFIDENCE, UNGROUNDED_VALUE, LOW_OCR_QUALITY | warning → review                                                                                                   | uncertain extraction or poor scan                                                           |

An invoice is `needs_review` if it has any error or one of the three uncertainty warnings. Manual correction re-runs validation and sets the corrected fields to confidence 1.0 / source `manual`; every change is stored in `corrections` with user and old/new value.

## Cross-document verification

`POST /api/reconcile` groups invoices by normalised invoice number across documents (PDF↔PDF, PDF↔Excel, …) and compares supplier, customer, date, currency, subtotal, tax, total and line-item count. A missing value on one side is not a conflict. Invoices present in only one of the selected documents are listed.

## Database schema

```mermaid
erDiagram
  documents ||--o{ document_pages : has
  documents ||--o{ invoices : yields
  documents ||--o{ processing_events : logs
  documents ||--o{ chunks : indexed_as
  invoices  ||--o{ validation_issues : has
  invoices  ||--o{ corrections : audited_by
  invoices  ||--o{ chunks : indexed_as
  documents { string id PK
    string filename
    string stored_path
    string file_type
    int size_bytes
    string sha256
    string status
    string stage
    int progress
    int page_count
    string text_method
    float ocr_confidence
    string error
    string error_kind
    int attempts
    int processing_ms
    datetime created_at }
  document_pages { int id PK
    string document_id FK
    int page_no
    string sheet_name
    text text
    string method
    float ocr_confidence }
  invoices { string id PK
    string document_id FK
    int segment_no
    int page_start
    int page_end
    string invoice_number
    string invoice_key
    string invoice_date
    string supplier_name
    string customer_name
    numeric subtotal
    numeric tax
    numeric total
    string currency
    json line_items
    json field_meta
    float overall_confidence
    string extraction_method
    string status }
  validation_issues { int id PK
    string invoice_id FK
    string code
    string severity
    string field
    text message }
  corrections { int id PK
    string invoice_id FK
    string field
    text old_value
    text new_value
    string user
    datetime created_at }
  processing_events { int id PK
    string document_id FK
    string stage
    string status
    text message
    int duration_ms
    datetime created_at }
  chunks { int id PK
    string document_id FK
    string invoice_id FK
    string kind
    int page_no
    text text
    blob embedding }
```

Indexes: `documents(status, created_at, sha256)`, `invoices(invoice_key, supplier_name, customer_name, invoice_date, total, status)`, plus foreign keys on every child table. Amounts are `NUMERIC(18,4)` (no float rounding in storage); API returns JSON numbers.

## Search

* **Keyword / filters**: supplier, customer, invoice number (substring, case-insensitive), currency, date range, total range, status, needs-review, file type; combinable with a text query.
* **Semantic**: query and chunks are embedded; cosine similarity via NumPy. Default embedder is offline (hashed word + character n-grams, with a small synonym map such as vendor→supplier, VAT→tax). The hashing backend checks for overlapping terms or synonyms. Explicit vendor and customer prefixes filter the corresponding party field. A recognized invoice number can select the exact invoice. The hashing backend is distinct from a neural model. Set `EMBEDDING_BACKEND=sbert` (and `pip install sentence-transformers`) for real semantic embeddings; the code path is implemented but was not exercised in this environment (no model download).
* **Hybrid** (default): `0.55 × semantic + 0.45 × keyword`.
* Vectors live in a `BLOB` column and are scored in-process, which is fine up to roughly 10⁵ chunks. For more, move to PostgreSQL + pgvector (or Qdrant) behind `search.py`.

## Design decisions and trade-offs

| Decision                                                         | Why                                                                                              | Trade-off                                                                                                            |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------- |
| Python/FastAPI for both API and pipeline                         | OCR, PDF and spreadsheet libraries are Python; one language avoids a Node↔Python bridge         | The brief suggested NestJS as an option, not a requirement                                                           |
| Documents table as the durable queue + in-process worker threads | No extra infrastructure; jobs survive restarts; atomic claim lets several processes share one DB | Not a replacement for Redis/BullMQ at high volume; swap `JobQueue.enqueue` and keep `process_document` unchanged |
| Rules first, LLM only when unsure                                | Fast, free and deterministic for clean documents; LLM cost/latency only where it helps           | Rules are template-sensitive; hybrid mode is where real-world accuracy would come from                               |
| Tesseract (CPU)                                                  | Free, no data leaves the machine                                                                 | Slow on poor scans (several seconds/page); a GPU OCR engine would be faster                                          |
| SQLite default, PostgreSQL via `DATABASE_URL`                  | Zero-setup demo; production-grade option                                                         | `docker-compose.yml` (Postgres) was written but not run in this environment                                        |
| A short global lock around "save + validate"                     | Makes duplicate detection deterministic across parallel workers                                  | Single-process only; across processes use a DB advisory lock / unique constraint                                     |

## Security measures implemented

API-key authentication (constant-time compare; `AUTH_REQUIRED`); content-based file-type check; extension allow-list; filename sanitisation and random storage names (no path traversal); upload size and files-per-request caps; image decompression-bomb guard, page and row limits; per-IP rate limit on uploads; CORS allow-list; no shell execution of user input; spreadsheets read with `data_only` (formulas never evaluated); LLM output is parsed as data and grounded against the source; prompt-injection mitigation (document text is delimited and declared as data, and model output is grounded, so injected text cannot add values that are not in the document); the API key is injected by nginx, never shipped in the JS bundle; container runs as a non-root user.

**Not implemented** (would be needed for a real deployment): per-user accounts/roles and tenant isolation, virus scanning of uploads, encryption at rest, HTTPS termination (put behind a TLS proxy), distributed rate limiting, audit-log immutability.
