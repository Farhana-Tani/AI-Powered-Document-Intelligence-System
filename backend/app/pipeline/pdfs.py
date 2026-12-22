"""PDF reading: digital text where available, OCR for scanned pages, per-page fault isolation."""
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import pymupdf

from ..errors import CorruptedFileError, EncryptedFileError, LimitExceededError, OcrError
from .layout import words_to_lines
from .ocr import ocr_png_bytes


@dataclass
class PageResult:
    page_no: int  # 1-based
    text: str = ""
    method: str = "digital"  # digital | ocr | failed
    ocr_confidence: float | None = None
    error: str | None = None
    sheet_name: str | None = None


def read_pdf(path, s, progress=None) -> list[PageResult]:
    try:
        doc = pymupdf.open(str(path))
    except Exception as e:
        raise CorruptedFileError("Cannot open PDF. The file may be incomplete or damaged.") from e
    try:
        if doc.needs_pass:
            raise EncryptedFileError("PDF is password protected")
        n = doc.page_count
        if n == 0:
            raise CorruptedFileError("PDF has no pages")
        if n > s.max_pdf_pages:
            raise LimitExceededError(f"PDF has {n} pages, limit is {s.max_pdf_pages}")
        results: dict[int, PageResult] = {}
        pending = []  # (page_no, png bytes) waiting for OCR
        done = 0

        def flush():
            nonlocal done
            if not pending:
                return
            with ThreadPoolExecutor(max_workers=s.ocr_workers) as ex:
                futs = [(pn, ex.submit(ocr_png_bytes, png, lang=s.ocr_lang, timeout=s.ocr_timeout))
                        for pn, png in pending]
                for pn, f in futs:
                    try:
                        r = f.result()
                        results[pn] = PageResult(pn, r.text, "ocr", r.confidence)
                    except Exception as e:
                        results[pn] = PageResult(pn, "", "failed", None, f"OCR failed: {e}")
            pending.clear()

        batch = max(4, s.ocr_workers * 2)
        for i in range(n):
            pn = i + 1
            try:
                page = doc[i]
                words = [(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")]
                text = words_to_lines(words)
                if len(re.sub(r"\s", "", text)) >= s.min_digital_chars:
                    results[pn] = PageResult(pn, text, "digital")
                else:
                    pix = page.get_pixmap(dpi=s.ocr_dpi, colorspace=pymupdf.csGRAY)
                    pending.append((pn, pix.tobytes("png")))
                    if len(pending) >= batch:
                        flush()
            except Exception as e:
                results[pn] = PageResult(pn, "", "failed", None, f"Page unreadable: {e}")
            done += 1
            if progress and (done % 5 == 0 or done == n):
                progress(done, n)
        flush()
        pages = [results[i] for i in sorted(results)]
        if all(p.method == "failed" for p in pages):
            if any((p.error or "").startswith("OCR") for p in pages):
                raise OcrError("No page could be read: " + (pages[0].error or ""))
            raise CorruptedFileError("No page of the PDF could be read")
        return pages
    finally:
        doc.close()
