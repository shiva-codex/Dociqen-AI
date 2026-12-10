"""Text extraction for PDF, DOCX, TXT and image files, with OCR fallback for scans."""
from __future__ import annotations

import io
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

import config
from .cleaner import clean_text
from .ocr import OCRUnavailable, ocr_available, ocr_image_bytes

log = logging.getLogger("dociqen.extract")

LOGICAL_PAGE_CHARS = 3000  # DOCX/TXT have no pages; group text into ~3,000-char pages
MIN_PAGE_TEXT = 25  # a PDF page with less text than this is treated as a scan


class ExtractionError(Exception):
    """The file could not be read; the message is safe to show to the user."""


@dataclass
class PageText:
    page_number: int
    text: str


@dataclass
class ExtractionResult:
    pages: list[PageText]
    ocr_used: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(len(p.text) for p in self.pages)


def sniff_matches(extension: str, head: bytes) -> bool:
    """Cheap magic-byte check so a renamed file is rejected early."""
    if extension == ".pdf":
        return head[:1024].lstrip().startswith(b"%PDF")
    if extension == ".docx":
        return head[:4] == b"PK\x03\x04"
    if extension == ".png":
        return head[:8] == b"\x89PNG\r\n\x1a\n"
    if extension in (".jpg", ".jpeg"):
        return head[:3] == b"\xff\xd8\xff"
    if extension == ".txt":
        return b"\x00" not in head[:4096]
    return False


def _logical_pages(text: str) -> list[PageText]:
    """Group paragraphs into ~LOGICAL_PAGE_CHARS pages for formats without pages."""
    pages: list[PageText] = []
    buffer: list[str] = []
    size = 0
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if buffer and size + len(paragraph) > LOGICAL_PAGE_CHARS:
            pages.append(PageText(len(pages) + 1, "\n\n".join(buffer)))
            buffer, size = [], 0
        buffer.append(paragraph)
        size += len(paragraph) + 2
    if buffer:
        pages.append(PageText(len(pages) + 1, "\n\n".join(buffer)))
    return pages


def _extract_txt(data: bytes) -> ExtractionResult:
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    else:  # pragma: no cover - latin-1 never fails
        raise ExtractionError("The text file could not be decoded.")
    return ExtractionResult(pages=_logical_pages(clean_text(text)))


def _extract_docx(data: bytes) -> ExtractionResult:
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("python-docx is not installed.") from exc
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("The DOCX file is corrupted or unreadable.") from exc

    blocks: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(child, document).text.strip()
            if text:
                blocks.append(text)
        elif tag == "tbl":
            table = Table(child, document)
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    value = cell.text.strip().replace("\n", " ")
                    if value and (not cells or cells[-1] != value):  # skip merged-cell repeats
                        cells.append(value)
                if cells:
                    blocks.append(" | ".join(cells))
    return ExtractionResult(pages=_logical_pages(clean_text("\n\n".join(blocks))))


def _render_page_jpeg(page) -> bytes:
    import pymupdf

    for dpi in (170, 130, 96):
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), alpha=False)
        data = pixmap.tobytes("jpeg", jpg_quality=75)
        if len(data) <= config.OCR_SPACE_MAX_BYTES or config.OCR_PROVIDER == "tesseract":
            return data
    return data


def _extract_pdf(data: bytes) -> ExtractionResult:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("PyMuPDF is not installed.") from exc
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ExtractionError("The PDF is corrupted or unreadable.") from exc

    with document:
        if document.needs_pass:
            raise ExtractionError("The PDF is password-protected. Remove the password and retry.")

        result = ExtractionResult(pages=[])
        scanned_pages: list[int] = []
        texts: dict[int, str] = {}
        for index, page in enumerate(document):
            text = clean_text(page.get_text("text", sort=True))
            texts[index] = text
            if len(text) < MIN_PAGE_TEXT:
                scanned_pages.append(index)

        if scanned_pages:
            if not ocr_available():
                result.warnings.append(
                    f"{len(scanned_pages)} page(s) look scanned but OCR is not configured, so they were skipped."
                )
            else:
                limit = config.OCR_MAX_PAGES
                if len(scanned_pages) > limit:
                    result.warnings.append(
                        f"OCR was limited to the first {limit} of {len(scanned_pages)} scanned pages."
                    )
                failures = 0
                for index in scanned_pages[:limit]:
                    try:
                        image_bytes = _render_page_jpeg(document[index])
                        recognised = clean_text(ocr_image_bytes(image_bytes, f"page-{index + 1}.jpg"))
                    except OCRUnavailable as exc:
                        failures += 1
                        log.warning("OCR failed on page %s: %s", index + 1, exc)
                        if failures == 1:
                            result.warnings.append(f"OCR failed on page {index + 1}: {exc}")
                        if failures >= 3:
                            result.warnings.append("OCR stopped after repeated failures.")
                            break
                        continue
                    if recognised:
                        texts[index] = recognised
                        result.ocr_used = True

        for index in range(len(document)):
            if texts.get(index):
                result.pages.append(PageText(index + 1, texts[index]))
    return result


def _extract_image(data: bytes, filename: str) -> ExtractionResult:
    if not ocr_available():
        raise ExtractionError(
            "Images need OCR, which is not configured. Set OCR_SPACE_API_KEY (or OCR_PROVIDER=tesseract) in .env."
        )
    try:
        text = clean_text(ocr_image_bytes(data, filename))
    except OCRUnavailable as exc:
        raise ExtractionError(f"OCR failed: {exc}") from exc
    pages = [PageText(1, text)] if text else []
    return ExtractionResult(pages=pages, ocr_used=True)


def extract_document(data: bytes, filename: str) -> ExtractionResult:
    """Extract cleaned text from `data`. Raises ExtractionError for unreadable files
    or files that contain no recoverable text."""
    extension = os.path.splitext(filename)[1].lower()
    if extension == ".pdf":
        result = _extract_pdf(data)
    elif extension == ".docx":
        result = _extract_docx(data)
    elif extension == ".txt":
        result = _extract_txt(data)
    elif extension in (".png", ".jpg", ".jpeg"):
        result = _extract_image(data, filename)
    else:
        raise ExtractionError(f"Unsupported file type: {extension or 'unknown'}")

    if result.char_count < 5:
        hint: Optional[str] = None
        if extension in (".pdf", ".png", ".jpg", ".jpeg"):
            hint = " If this is a scan, configure OCR (see README) and upload again."
        raise ExtractionError("No readable text was found in this file." + (hint or ""))
    return result
