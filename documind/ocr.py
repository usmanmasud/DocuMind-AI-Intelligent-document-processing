"""Free, local OCR for scanned PDFs and images, using the open-source Tesseract engine.

Tesseract is a separate program: install it with `winget install UB-Mannheim.TesseractOCR`
on Windows, `apt-get install tesseract-ocr` on Debian/Ubuntu, or `brew install tesseract` on
macOS. The Docker image includes it. When it is missing, OCR is reported as unavailable and
documents without a text layer are flagged for manual review instead.
"""

from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"}
WINDOWS_DEFAULTS = [
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
]
# Pages are rendered at this resolution before OCR; 300 DPI is Tesseract's sweet spot.
RENDER_DPI = 300
MAX_OCR_PAGES = int(os.environ.get("DOCUMIND_OCR_MAX_PAGES", "20"))


class OCRError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def tesseract_path() -> str | None:
    configured = os.environ.get("TESSERACT_CMD", "").strip()
    if configured and Path(configured).exists():
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in WINDOWS_DEFAULTS:
        if candidate.exists():
            return str(candidate)
    return None


@lru_cache(maxsize=1)
def ocr_available() -> bool:
    if os.environ.get("DOCUMIND_OCR", "on").lower() in {"off", "0", "false"}:
        return False
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return tesseract_path() is not None


def ocr_version() -> str | None:
    if not ocr_available():
        return None
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    try:
        return str(pytesseract.get_tesseract_version())
    except Exception:  # noqa: BLE001
        return None


def _prepare(image):
    """Greyscale and upscale small images: both noticeably improve Tesseract's accuracy."""
    from PIL import ImageOps

    image = ImageOps.exif_transpose(image).convert("L")
    if image.width < 1500:
        scale = 1500 / image.width
        image = image.resize((int(image.width * scale), int(image.height * scale)))
    return image


def _ocr_image(image) -> str:
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    # psm 6 treats the page as one block of text, which keeps label/value pairs on the same line.
    return pytesseract.image_to_string(_prepare(image), config="--psm 6")


def ocr_file(path: Path) -> tuple[str, int]:
    """Return (text, pages_read) for an image or a PDF without a text layer."""
    if not ocr_available():
        raise OCRError("OCR is not available: install Tesseract to read scanned documents.")
    ext = path.suffix.lower()
    try:
        if ext in IMAGE_EXTENSIONS:
            from PIL import Image

            with Image.open(path) as img:
                return _ocr_image(img).strip(), 1
        if ext == ".pdf":
            import pypdfium2 as pdfium

            pdf = pdfium.PdfDocument(str(path))
            try:
                texts = []
                for i in range(min(len(pdf), MAX_OCR_PAGES)):
                    bitmap = pdf[i].render(scale=RENDER_DPI / 72)
                    texts.append(_ocr_image(bitmap.to_pil()))
                return "\n\n".join(t.strip() for t in texts).strip(), len(texts)
            finally:
                pdf.close()
    except OCRError:
        raise
    except Exception as e:  # noqa: BLE001
        raise OCRError(f"OCR failed: {e}") from e
    raise OCRError(f"OCR does not support {ext} files.")


def needs_ocr(text: str, pages: int) -> bool:
    """A document needs OCR when it has almost no machine-readable text."""
    return len(text.strip()) < 25 * max(pages, 1)
