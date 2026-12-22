
# DocIntel

### AI-Powered Document Intelligence System

DocIntel is a document processing application designed to make invoice handling faster and more reliable. It accepts business documents, extracts invoice information, checks financial values, and allows users to review and correct the results.

The application supports digital PDFs, scanned documents, images, Excel spreadsheets, and CSV files. It combines document parsing, OCR, local AI-assisted extraction, data validation, and search in one system.

## Project Demonstration

Watch the complete project demonstration:

[![DocIntel Project Demonstration](https://img.youtube.com/vi/4CfDaZG8Od8/hqdefault.jpg)](https://youtu.be/4CfDaZG8Od8)

[Watch the full demonstration on YouTube](https://youtu.be/4CfDaZG8Od8)

## Main Features

**1. Document Upload and Processing**

- Upload multiple documents at once.
- Support PDF, JPG, PNG, TIFF, XLSX, XLS, and CSV.
- Process multi-page PDFs and multiple spreadsheet sheets.
- Handle unreadable and corrupted documents.

**2. Text Extraction and OCR**

- Extract text directly from digital PDFs.
- Use Tesseract OCR for scanned documents and images.
- Parse structured Excel and CSV data.
- Retain extracted text for document review.

**3. Invoice Information Extraction**

The system extracts the following information:

- Invoice number
- Invoice date
- Supplier name
- Customer name
- Subtotal
- Tax
- Total amount
- Currency
- Invoice line items

Missing or uncertain information is not automatically treated as confirmed data.

**4. Local AI Integration**

- Ollama provides the local model runtime.
- Qwen 2.5 1.5B assists with uncertain invoice extraction.
- Hybrid extraction combines rule-based processing and local AI.
- Model results are checked against available document text.
- Rule-based fallback is available when AI processing fails.

**5. Data Validation and Manual Review**

- Identify missing invoice fields.
- Check numerical inconsistencies.
- Validate subtotal, tax, line items, and total.
- Identify potential duplicate invoices.
- Flag records requiring manual review.
- Allow users to correct extracted information.
- Maintain correction history.

**6. Document Search**

- Keyword-based search.
- Meaning-oriented local search.
- Combined search modes.
- Filtering by supplier and invoice information.

**7. Cross-Document Verification**

- Compare PDF invoices with other PDF invoices.
- Compare PDF invoices with Excel records.
- Identify matching and inconsistent financial information.

**8. Backend API**

- Document upload and processing status.
- Extracted invoice results.
- Document search.
- Manual corrections.
- Failed-job reprocessing.
- Cross-document comparison.

## Technology Stack

| Component              | Technology        |
| ---------------------- | ----------------- |
| Frontend               | React, Vite       |
| Backend                | Python, FastAPI   |
| Local AI Runtime       | Ollama            |
| AI Model               | Qwen 2.5 1.5B     |
| OCR                    | Tesseract OCR     |
| Spreadsheet Processing | pandas, openpyxl  |
| Database               | SQLite            |
| API Documentation      | Swagger / OpenAPI |
| Testing                | pytest            |

## Project Structure

```text
DocIntel/
│
├── backend/
│   ├── app/
│   │   ├── extraction/
│   │   ├── pipeline/
│   │   ├── main.py
│   │   ├── models.py
│   │   ├── validation.py
│   │   ├── search.py
│   │   └── reconcile.py
│   │
│   ├── eval/
│   ├── tests/
│   ├── local_ai.py
│   ├── requirements.txt
│   └── requirements-dev.txt
│
├── frontend/
│   ├── src/
│   ├── templates/
│   └── package.json
│
├── docs/
│   ├── ARCHITECTURE.md
│   ├── EVALUATION.md
│   ├── TEST_RESULTS.txt
│   ├── AI_DISCLOSURE.md
│   └── VERIFICATION.md
│
├── examples/
│   ├── 01_upload/
│   ├── 02_cross_check/
│   └── 03_failure/
│
├── README.md
├── .env.example
├── .gitignore
└── docker-compose.yml
```

## Getting Started on Windows

### Requirements

Install the following software before running the application:

- Python 3.11 or newer
- Node.js 20 or newer
- Git
- Tesseract OCR with English language data
- Ollama (for local AI extraction)

### 1. Clone the Repository

```bash
git clone https://github.com/Farhana-Tani/AI-Powered-Document-Intelligence-System.git

cd AI-Powered-Document-Intelligence-System
```

### 2. Set Up the Backend

Open Command Prompt in the project folder.

```cmd
cd backend

py -3 -m venv .venv

.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Add Tesseract to the current terminal's PATH if Windows cannot locate it:

```cmd
set "PATH=%ProgramFiles%\Tesseract-OCR;%PATH%"
```

### 3. Set Up Ollama and Qwen

Install and open Ollama.

Download the model once:

```bash
ollama pull qwen2.5:1.5b
```

Check the installed model:

```bash
ollama list
```

Make sure Ollama is running before starting local AI processing.

### 4. Start the Backend with Local AI

From the backend folder, run:

```cmd
set "PATH=%ProgramFiles%\Tesseract-OCR;%PATH%"

set "PY=%CD%\.venv\Scripts\python.exe"
```

First, run the local AI sample check:

```cmd
"%PY%" local_ai.py
```

After the sample check, start the backend:

```cmd
"%PY%" local_ai.py --serve
```

Keep this terminal open while using the application.

The local AI launcher uses the Qwen model through Ollama. Hybrid extraction uses rule-based processing and consults the model when needed.

### 5. Start the Frontend

Open a second terminal in the project root.

```cmd
cd frontend

npm ci

npm run dev
```

The frontend will start locally.

### 6. Open the Application

| Service           | Address                    |
| ----------------- | -------------------------- |
| Frontend          | http://localhost:5173      |
| Backend API       | http://localhost:8000      |
| API Documentation | http://localhost:8000/docs |

The frontend communicates with the backend through the configured API proxy.

## Running Without Local AI

For rule-based extraction without Ollama, start the backend using Uvicorn instead of the local AI launcher.

From the backend directory:

```cmd
set "PATH=%ProgramFiles%\Tesseract-OCR;%PATH%"

.venv\Scripts\python.exe -m uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000
```

Start the frontend separately using the commands described above.

## API Endpoints

The application provides REST API endpoints for the main operations.

| Method | Endpoint                          | Purpose                                |
| ------ | --------------------------------- | -------------------------------------- |
| POST   | `/api/documents`                | Upload documents                       |
| GET    | `/api/documents`                | List documents                         |
| GET    | `/api/documents/{id}`           | Document details                       |
| GET    | `/api/documents/{id}/status`    | Processing status                      |
| GET    | `/api/documents/{id}/results`   | Extracted results                      |
| GET    | `/api/documents/{id}/text`      | Extracted text                         |
| POST   | `/api/documents/{id}/reprocess` | Reprocess a document                   |
| DELETE | `/api/documents/{id}`           | Delete a document                      |
| GET    | `/api/invoices`                 | List invoices                          |
| GET    | `/api/invoices/{id}`            | Invoice details and correction history |
| PATCH  | `/api/invoices/{id}`            | Update invoice information             |
| GET    | `/api/review-queue`             | Review flagged invoices                |
| GET    | `/api/search`                   | Search documents                       |
| POST   | `/api/reconcile`                | Compare documents                      |
| GET    | `/api/stats`                    | Processing statistics                  |
| GET    | `/health`                       | Health check                           |

Interactive API documentation:

http://localhost:8000/docs

## Testing

Automated tests are included in the backend test directory.

To run the tests:

```cmd
cd backend

.venv\Scripts\python.exe -m pytest
```

The bundled test report records 83 passing tests.

Tests cover:

- PDF processing
- OCR
- Spreadsheet parsing
- Information extraction
- Data validation
- API operations
- Manual review
- Failure scenarios

See [Test Results](docs/TEST_RESULTS.txt).

## Evaluation

The project includes an evaluation pipeline for measuring extraction accuracy, processing time, document success rate, and failure rate.

To run the evaluation:

```cmd
cd backend

.venv\Scripts\python.exe -m eval.run_eval
```

To generate the evaluation report:

```cmd
.venv\Scripts\python.exe -m eval.report eval/results.json > ../docs/EVALUATION.md
```

The bundled evaluation uses synthetic documents and labelled invoice data.

See [Evaluation Report](docs/EVALUATION.md) for the methodology, measured results, and limitations.

## Sample Documents

Sample documents are provided in the `examples/` directory.

| Folder              | Contents                                             |
| ------------------- | ---------------------------------------------------- |
| `01_upload/`      | Digital PDFs, scanned image, Excel, and CSV          |
| `02_cross_check/` | PDF and Excel comparison samples, duplicate invoices |
| `03_failure/`     | Intentionally corrupted PDF                          |

These files can be used to test the main application features.

## Documentation

Additional technical information is available in the `docs/` directory:

- [System Architecture and Database Schema](docs/ARCHITECTURE.md)
- [Evaluation Report](docs/EVALUATION.md)
- [Automated Test Results](docs/TEST_RESULTS.txt)
- [AI-Assisted Development Disclosure](docs/AI_DISCLOSURE.md)
- [Verification Details](docs/VERIFICATION.md)

## Limitations and Notes

- The supplied evaluation dataset is synthetic.
- OCR accuracy depends on scan quality and document layout.
- Uncertain extraction results should be reviewed by a user.
- The Qwen integration has been checked separately; the bundled 98.2% rules-based evaluation result is not a full Qwen model accuracy result.
- The default local development configuration uses SQLite without authentication. Authentication and security configuration are required before exposing the application to an external network.
- Docker configuration is provided, but the Docker deployment was not verified as part of the documented local testing.

## AI-Assisted Development Disclosure

AI-assisted tools were used during development, implementation support, code review, testing guidance, and documentation.

The original implementation, subsequent review, and local AI integration are documented in [AI Disclosure](docs/AI_DISCLOSURE.md).

## Project Information

**Project:** AI-Powered Document Intelligence System

**Project Name:** DocIntel

**Project Type:** AI Engineer Technical Assignment

**Repository:** [GitHub – DocIntel](https://github.com/Farhana-Tani/AI-Powered-Document-Intelligence-System)

**Demonstration:** [Watch the DocIntel Project Video](https://youtu.be/4CfDaZG8Od8)

---

Thank you for visiting the DocIntel project repository.
