"""Image files (JPG, PNG, TIFF incl. multi-frame) -> OCR."""
from PIL import Image, ImageSequence, UnidentifiedImageError

from ..errors import CorruptedFileError, LimitExceededError, OcrError
from .ocr import ocr_image
from .pdfs import PageResult


def read_image(path, s, progress=None) -> list[PageResult]:
    Image.MAX_IMAGE_PIXELS = s.max_image_pixels  # decompression-bomb guard
    try:
        with Image.open(path) as probe:
            probe.verify()
        im = Image.open(path)
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError, ValueError) as e:
        raise CorruptedFileError(f"Cannot read image: {e}") from e
    pages = []
    try:
        count = getattr(im, "n_frames", 1)
        if count > s.max_pdf_pages:
            raise LimitExceededError(f"Image has {count} frames")
        for i, fr in enumerate(ImageSequence.Iterator(im), 1):
            try:
                fr.load()
                r = ocr_image(fr.copy(), lang=s.ocr_lang, timeout=s.ocr_timeout)
                pages.append(PageResult(i, r.text, "ocr", r.confidence))
            except Exception as e:
                pages.append(PageResult(i, "", "failed", None, f"OCR failed: {e}"))
            if progress:
                progress(i, count)
    except (OSError, Image.DecompressionBombError) as e:
        raise CorruptedFileError(f"Image is corrupted: {e}") from e
    finally:
        im.close()
    if all(p.method == "failed" for p in pages):
        if any((p.error or "").startswith("OCR") for p in pages):  # OCR engine trouble (e.g. timeout) is transient: retry
            raise OcrError("Image could not be read: " + (pages[0].error or ""))
        raise CorruptedFileError("Image could not be read: " + (pages[0].error or ""))
    return pages
