"""Turn uploaded files into plain text."""

from __future__ import annotations

import csv
import io
from pathlib import Path

SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".csv", ".docx", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"}

MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".bmp": "image/bmp",
}


class UnsupportedFileError(ValueError):
    pass


def extract_text(path: Path) -> tuple[str, int]:
    """Return (text, page_count). Images return empty text: OCR or Claude reads them."""
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFileError(f"Unsupported file type: {ext or 'unknown'}")
    if ext == ".pdf":
        return _pdf(path)
    if ext == ".docx":
        return _docx(path), 1
    if ext == ".csv":
        return _csv(path), 1
    if ext in IMAGE_EXTENSIONS:
        return "", 1
    return _read_text(path.read_bytes()), 1


def _read_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _pdf(path: Path) -> tuple[str, int]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = [(page.extract_text() or "") for page in reader.pages]
    return "\n\n".join(pages).strip(), len(reader.pages)


def _docx(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append("  ".join(cell.text for cell in row.cells))
    return "\n".join(parts).strip()


def _csv(path: Path) -> str:
    text = _read_text(path.read_bytes())
    rows = csv.reader(io.StringIO(text))
    return "\n".join("  ".join(row) for row in rows)
