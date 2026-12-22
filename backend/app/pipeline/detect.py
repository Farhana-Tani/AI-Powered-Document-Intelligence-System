"""Content-based file type detection. The extension is never trusted on its own."""
import csv
from pathlib import Path

from ..errors import UnsupportedFileError

ALLOWED_EXT = {".pdf": "pdf", ".jpg": "jpg", ".jpeg": "jpg", ".png": "png", ".tif": "tiff", ".tiff": "tiff",
               ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv"}


def sniff(head: bytes, ext: str) -> str | None:
    if head.startswith(b"%PDF") or b"%PDF" in head[:1024]:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head.startswith(b"PK\x03\x04"):
        return "xlsx" if ext in (".xlsx", ".xlsm") else None
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls" if ext == ".xls" else None
    if ext == ".csv" and looks_like_text(head):
        return "csv"
    return None


def looks_like_text(head: bytes) -> bool:
    if b"\x00" in head and not (head.startswith(b"\xff\xfe") or head.startswith(b"\xfe\xff")):
        return False
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            head.decode(enc)
            return True
        except UnicodeDecodeError:
            continue
    return False


def detect_file_type(path: Path, original_name: str) -> str:
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise UnsupportedFileError(f"Unsupported extension '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXT))}")
    with open(path, "rb") as f:
        head = f.read(4096)
    if not head:
        raise UnsupportedFileError("File is empty")
    kind = sniff(head, ext)
    if kind is None:
        raise UnsupportedFileError(f"Content of '{original_name}' does not match its '{ext}' extension")
    expected = ALLOWED_EXT[ext]
    if kind != expected and not (expected == "csv" and kind == "csv"):
        raise UnsupportedFileError(f"File content is {kind} but extension says {ext}")
    return kind
