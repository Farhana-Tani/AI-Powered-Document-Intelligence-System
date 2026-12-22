class ProcessingError(Exception):
    """Base error. `permanent` errors are never retried automatically."""
    kind = "processing_error"
    permanent = False


class UnsupportedFileError(ProcessingError):
    kind, permanent = "unsupported", True


class CorruptedFileError(ProcessingError):
    kind, permanent = "corrupted", True


class EncryptedFileError(ProcessingError):
    kind, permanent = "encrypted", True


class LimitExceededError(ProcessingError):
    kind, permanent = "limit_exceeded", True


class OcrError(ProcessingError):
    kind = "ocr_error"

PUBLIC_ERRORS = {
    "encrypted": "This PDF is password protected. Upload a copy you can open without a password.",
    "limit_exceeded": "This document exceeds a processing limit. Reduce its size and try again.",
    "unsupported": "The document format is unsupported or does not match the file extension.",
    "ocr_error": "OCR could not read this document. Check Tesseract and the selected language.",
    "no_invoice_data": "No invoice data could be extracted from this document.",
    "internal_error": "Processing stopped unexpectedly. Check the backend log.",
}


def public_error(kind, file_type):
    if kind == "corrupted":
        label = "PDF" if file_type == "pdf" else "file"
        return f"Cannot open this {label}. It may be incomplete or damaged. Upload a valid copy."
    return PUBLIC_ERRORS.get(kind, "Processing failed. Check the file or the backend log.")


def page_error(message):
    if not message:
        return None
    return "OCR failed for this page." if message.startswith("OCR") else "This page could not be read."


def event_message(event, file_type):
    """Protect old databases too. A previous version stored raw exception text."""
    import re
    if event.stage != "error":
        return event.message
    message = event.message or ""
    match = re.match(r"Attempt (\d+): (.*)", message, re.S)
    head = f"Attempt {match[1]}: " if match else ""
    raw = match[2] if match else message
    suffix = " (will retry)" if raw.endswith(" (will retry)") else ""
    detail = raw.removesuffix(suffix) if suffix else raw
    safe = set(PUBLIC_ERRORS.values()) | {public_error("corrupted", file_type)}
    if detail not in safe:
        detail = (public_error("corrupted", file_type)
                  if detail.startswith(("Cannot open PDF", "Cannot read image", "Cannot open workbook"))
                  else "Processing failed. See the document status.")
    return head + detail + suffix
