# DocIntel – AI-powered document intelligence system

Upload invoices, receipts, scans and spreadsheets → text is extracted (digital text layer, OCR, or spreadsheet parsing) → invoice fields are extracted as structured JSON → results are validated → everything is searchable, reviewable and correctable through a REST API and a React UI.

| Brief task                                                                                                 | Where it lives                                                            |
| ---------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| 1 Document processing (PDF, JPG, PNG, TIFF, XLSX, XLS, CSV; OCR; multi-page; multi-sheet; corrupted files) | `backend/app/pipeline/`                                                 |
| 2 AI extraction and grounding checks                                                                       | `backend/app/extraction/`                                               |
| 3 Validation + manual-review flags                                                                         | `backend/app/validation.py`, `services.py`                            |
| 4 REST API + background jobs                                                                               | `backend/app/main.py`, `worker.py`, `orchestrator.py`               |
| 5 Database + keyword/semantic search                                                                       | `backend/app/models.py`, `search.py`, `embeddings.py`               |
| 6 React frontend                                                                                           | `frontend/src/`                                                         |
| 7 Tests + evaluation                                                                                       | `backend/tests/` (83 tests), `backend/eval/`, `docs/EVALUATION.md`  |
| PDF↔PDF and PDF↔Excel cross-verification (from the scenario)                                             | `backend/app/reconcile.py`, `POST /api/reconcile`, "Cross-check" page |

Docs: [architecture + schema + decisions](docs/ARCHITECTURE.md) · [evaluation report](docs/EVALUATION.md) · [test results](docs/TEST_RESULTS.txt) · [AI prompts &amp; disclosure](docs/AI_DISCLOSURE.md) · [walkthrough script](docs/WALKTHROUGH_SCRIPT.md)

## Windows quick check

Extract the archive into a separate folder. Keep the existing project and its database in place. Open `CHECK_WINDOWS.cmd` to run the backend tests. It uses the Python environment in this copy first, then checks `%USERPROFILE%\Downloads\docintel\docintel\backend\.venv`. The check uses temporary databases. It does not install packages, start a server or call a live model. A configured system should report 83 passed. Skipped OCR tests mean you should check the Tesseract installation.

For a fresh Windows setup, install Python 3.11 or newer, Node 20 or newer and Tesseract with English language data. Start Command Prompt in the folder containing this README. Run these commands once to create the Python environment in the new copy.

```bat
cd backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

If you already have the original working environment, you can instead point `PY` in the commands below to the absolute path of its python.exe. Stop any previous DocIntel server on the same port before starting this copy. In a new Command Prompt at the project root, run the following for **local AI**. The model only needs to be downloaded once. Ollama should be running on this computer.

```bat
cd backend
set "PATH=%ProgramFiles%\Tesseract-OCR;%PATH%"
set "PY=%CD%\.venv\Scripts\python.exe"
ollama list
"%PY%" local_ai.py
"%PY%" local_ai.py --serve
```

If needed, download the model with `ollama pull qwen2.5:1.5b`. The sample checks EV-0001 using a temporary database and prints the raw model score and final score separately. The loopback server uses `backend/data/ollama` inside this copy. Hybrid mode consults the model for uncertain extraction. It can take minutes during the first load. A failed model request leaves a rules-based result and an event. Text longer than 6,000 characters per model request uses rules. The Ollama launcher disables the hosted client.

For **rules only**, use `"%PY%" -m uvicorn app.main:app_factory --factory --port 8000` in place of both local_ai.py commands with no hosted API key configured. Start the frontend in a second Command Prompt at the project root.

```bat
cd frontend
npm ci
npm run dev
```

Open [the app](http://localhost:5173) and [API docs](http://localhost:8000/docs). Use the synthetic examples in [the walkthrough](docs/WALKTHROUGH_SCRIPT.md). A deliberately truncated PDF should fail each time. Manual reprocessing starts a new attempt counter. Documents with corrections or approvals are protected from reprocessing. Upload a separate copy to keep existing decisions.

See [verification details](docs/VERIFICATION.md) for test scope, results from the earlier Windows installation, and checks still to perform. The script is a recording guide. Record the walkthrough and provide the repository and video links separately.

## Local setup on Linux or macOS

Requirements: Python 3.11+, Node 20+, **Tesseract OCR** (`sudo apt install tesseract-ocr` / `brew install tesseract` / Windows installer).

```bash
# 1. backend
cd backend
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app_factory --factory --port 8000        # API docs: http://localhost:8000/docs

# 2. frontend (new terminal)
cd frontend
npm ci
npm run dev                                               # http://localhost:5173
```

With no configuration it runs on SQLite, without authentication, in **rules** extraction mode. To turn on AI extraction set `ANTHROPIC_API_KEY` (and leave `EXTRACTION_MODE=hybrid`). Use `.env.example` as a reference. For direct runs, export settings in the shell before startup. Only use a hosted provider when allowed to send it document text. Set ANTHROPIC_MODEL to a model available to the account. For local AI, use `python local_ai.py --serve` from the activated backend environment.

## Docker (PostgreSQL + nginx)

```bash
cp .env.example .env        # set API_KEY and DATA_DIR=/data in .env for Compose
docker compose up --build   # UI on http://localhost:8080
```

> The compose file and Dockerfiles were written but **not run** in the environment where this was built (no Docker available). The local setup above is what was tested.

## Using the API

```bash
curl -F "files=@invoice.pdf" -F "files=@sheet.xlsx" localhost:8000/api/documents      # upload several
curl localhost:8000/api/documents/<id>/status                                          # progress
curl localhost:8000/api/documents/<id>/results                                         # structured JSON
curl -X PATCH localhost:8000/api/invoices/<invoice_id> -H 'Content-Type: application/json' -d '{"total": 275.00, "user": "sam"}'
curl "localhost:8000/api/search?q=freight&mode=hybrid&supplier=acme&min_total=100"
```

(When `AUTH_REQUIRED=true` add `-H "X-API-Key: …"`.)

| Method & path                                                                                                        | Purpose                                                                        |
| -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `POST /api/documents`                                                                                              | upload one or many files (accepted / rejected lists)                           |
| `GET /api/documents` · `/{id}` · `/{id}/status` · `/{id}/results` · `/{id}/text` · `/{id}/file`     | list, detail + history, progress, structured results, extracted text, original |
| `POST /api/documents/{id}/reprocess` · `POST /api/documents/reprocess-failed` · `DELETE /api/documents/{id}` | re-run, bulk retry, delete                                                     |
| `GET /api/invoices` · `/{id}`                                                                                   | filtered invoice list, detail + correction history                             |
| `PATCH /api/invoices/{id}` · `POST /api/invoices/{id}/approve`                                                  | manual correction (re-validates), approve as is                                |
| `GET /api/review-queue`                                                                                            | invoices needing review                                                        |
| `GET /api/search`                                                                                                  | keyword / semantic / hybrid + filters                                          |
| `POST /api/reconcile`                                                                                              | cross-document comparison                                                      |
| `GET /api/stats` · `GET /health`                                                                                | success/failure rate, queue depth, timings                                     |

Example result (one invoice):

```json
{"invoice_number":"INV-2024-0042","invoice_date":"2024-03-05","supplier_name":"Acme Industrial Supplies Ltd",
 "customer_name":"Contoso Limited","subtotal":250.0,"tax":25.0,"total":275.0,"currency":"USD",
 "line_items":[{"description":"Steel bracket","quantity":4.0,"unit_price":12.5,"amount":50.0}],
 "field_meta":{"total":{"confidence":0.9,"source":"rule","evidence":"Total  $275.00"}},
 "status":"ok","issues":[]}
```

A field that is absent is `null` with no confidence entry; it is never filled in.

## Tests and evaluation

Use the activated backend Python environment and start in the repository root. For comparison with the bundled results, unset the hosted API key and use rules mode with the default hashing embedder. The evaluation writes `backend/eval/results.json`. The last command regenerates the Markdown report.

```bash
cd backend
pytest                                   # 83 tests: readers, OCR, spreadsheets, extraction, validation, API, failure modes
python -m eval.run_eval     # builds the labelled dataset, measures accuracy/time/failure rate, runs a 1000-page test
python -m eval.report eval/results.json > ../docs/EVALUATION.md
```

## Configuration highlights

`EXTRACTION_MODE` (`rules`|`hybrid`|`llm`), `WORKERS`, `OCR_WORKERS`, `MAX_UPLOAD_MB`, `MAX_PDF_PAGES`, `DATE_ORDER` (`DMY`/`MDY` for ambiguous dates such as 03/04/2024), `LOW_CONFIDENCE`, `EMBEDDING_BACKEND`, `DATABASE_URL`, `API_KEYS`. Full list in `backend/app/config.py`.



---

## Project Demonstration Video

Watch the complete DocIntel project walkthrough:

[![Watch DocIntel Demo](https://img.youtube.com/vi/4CfDaZG8Od8/hqdefault.jpg)](https://youtu.be/4CfDaZG8Od8)

[Watch Full Video on YouTube](https://youtu.be/4CfDaZG8Od8)
