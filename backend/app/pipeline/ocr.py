"""OCR with image preparation, a quality score and a second attempt for poor scans."""
import io
import os
from dataclasses import dataclass

import numpy as np
import pytesseract
from PIL import Image, ImageFilter, ImageOps

from ..errors import OcrError
from .layout import words_to_lines

# Tesseract is multi-threaded (OpenMP). We already run several OCR jobs in parallel, so let each use one thread;
# otherwise parallel jobs oversubscribe the CPU and can stall until the timeout.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")


@dataclass
class OcrResult:
    text: str
    confidence: float  # 0-100 mean word confidence
    passes: int = 1


def _otsu(arr: np.ndarray) -> int:
    hist = np.bincount(arr.ravel(), minlength=256).astype(float)
    total, sum_all = arr.size, (np.arange(256) * hist).sum()
    w_b = sum_b = 0.0
    best, thr = 0.0, 127
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        var = w_b * w_f * (m_b - m_f) ** 2
        if var > best:
            best, thr = var, t
    return thr


def _deskew(img: Image.Image, max_angle=6.0) -> Image.Image:
    small = img.copy()
    small.thumbnail((700, 700))
    arr = (np.array(small.convert("L")) < 128)
    if arr.sum() < 50:
        return img
    best_a, best_v = 0.0, -1.0
    for a in np.arange(-max_angle, max_angle + 0.01, 0.5):
        r = Image.fromarray((arr * 255).astype("uint8")).rotate(a, fillcolor=0)
        v = np.var(np.array(r).sum(axis=1))
        if v > best_v:
            best_a, best_v = a, v
    if abs(best_a) < 0.4:
        return img
    return img.rotate(best_a, expand=True, fillcolor=255, resample=Image.BICUBIC)


def prepare(img: Image.Image, enhanced=False, target_width=1800) -> Image.Image:
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img.convert("RGBA"), mask=img.convert("RGBA").split()[-1])
        img = bg
    g = ImageOps.grayscale(img)
    if g.width < target_width:
        s = target_width / g.width
        g = g.resize((target_width, int(g.height * s)), Image.LANCZOS)
    g = ImageOps.autocontrast(g, cutoff=1)
    if enhanced:
        g = g.filter(ImageFilter.MedianFilter(3))
        thr = _otsu(np.array(g))
        g = g.point(lambda p, t=thr: 255 if p > t else 0)
        g = _deskew(g.convert("L"))
    return g


def _run(img, lang, psm, timeout):
    try:
        d = pytesseract.image_to_data(img, lang=lang, config=f"--psm {psm}", output_type=pytesseract.Output.DICT,
                                      timeout=timeout)
    except pytesseract.TesseractNotFoundError as e:
        raise OcrError("Tesseract is not installed") from e
    except RuntimeError as e:  # timeout
        raise OcrError(f"OCR timed out: {e}") from e
    words, confs = [], []
    for i, t in enumerate(d["text"]):
        if not str(t).strip():
            continue
        c = float(d["conf"][i])
        if c < 0:
            continue
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        words.append((x, y, x + w, y + h, t))
        confs.append(c)
    return words_to_lines(words), (sum(confs) / len(confs) if confs else 0.0)


def ocr_image(img: Image.Image, lang="eng", timeout=90, good_conf=70.0) -> OcrResult:
    """First pass on a lightly prepared image; retry with binarisation + deskew when confidence is low."""
    try:
        base = prepare(img, enhanced=False)
        text, conf = _run(base, lang, 6, timeout)
        if conf >= good_conf and text.strip():
            return OcrResult(text, conf, 1)
        enh = prepare(img, enhanced=True)
        text2, conf2 = _run(enh, lang, 6, timeout)
        if conf2 > conf or not text.strip():
            return OcrResult(text2, conf2, 2)
        return OcrResult(text, conf, 2)
    except OcrError:
        raise
    except Exception as e:  # PIL / numpy problems on odd images
        raise OcrError(f"OCR failed: {e}") from e


def ocr_png_bytes(data: bytes, **kw) -> OcrResult:
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        return ocr_image(im, **kw)
