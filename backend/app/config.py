"""Central configuration. Every value can be overridden with an environment variable."""
import os
from pathlib import Path


def _int(name, default):
    return int(os.getenv(name, default))


def _bool(name, default):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self, **overrides):
        self.data_dir = Path(os.getenv("DATA_DIR", "./data")).resolve()
        self.database_url = os.getenv("DATABASE_URL", "")
        # --- security
        self.api_keys = [k.strip() for k in os.getenv("API_KEYS", "").split(",") if k.strip()]
        self.auth_required = _bool("AUTH_REQUIRED", bool(self.api_keys))
        self.cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
        self.max_upload_mb = _int("MAX_UPLOAD_MB", 100)
        self.max_files_per_request = _int("MAX_FILES_PER_REQUEST", 50)
        self.rate_limit_per_minute = _int("RATE_LIMIT_PER_MINUTE", 120)  # uploads, per client IP
        # --- processing limits
        self.max_pdf_pages = _int("MAX_PDF_PAGES", 2000)
        self.max_sheet_rows = _int("MAX_SHEET_ROWS", 200_000)
        self.max_image_pixels = _int("MAX_IMAGE_PIXELS", 60_000_000)
        self.min_digital_chars = _int("MIN_DIGITAL_CHARS", 25)  # fewer chars on a PDF page => OCR it
        self.ocr_dpi = _int("OCR_DPI", 200)
        self.ocr_lang = os.getenv("OCR_LANG", "eng")
        self.ocr_timeout = _int("OCR_TIMEOUT", 90)
        self.ocr_workers = _int("OCR_WORKERS", max(1, min(4, (os.cpu_count() or 2))))
        self.low_ocr_confidence = float(os.getenv("LOW_OCR_CONFIDENCE", 60))
        # --- queue
        self.workers = _int("WORKERS", 2)
        self.max_attempts = _int("MAX_ATTEMPTS", 3)
        # --- extraction
        self.anthropic_api_key = os.getenv("ANTHROPIC_API_KEY", "")
        self.anthropic_model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
        self.extraction_mode = os.getenv("EXTRACTION_MODE", "hybrid")  # rules | hybrid | llm
        self.llm_concurrency = _int("LLM_CONCURRENCY", 6)
        self.llm_max_chars = _int("LLM_MAX_CHARS", 24_000)
        self.date_order = os.getenv("DATE_ORDER", "DMY")  # how to read 03/04/2024
        self.low_confidence = float(os.getenv("LOW_CONFIDENCE", 0.6))
        # --- search
        self.embedding_backend = os.getenv("EMBEDDING_BACKEND", "hashing")  # hashing | sbert
        self.sbert_model = os.getenv("SBERT_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
        for k, v in overrides.items():
            setattr(self, k, v)
        self.upload_dir = self.data_dir / "uploads"
        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir / 'docintel.db'}"
        self.effective_mode = self.extraction_mode  # Context downgrades to "rules" when no LLM client exists
