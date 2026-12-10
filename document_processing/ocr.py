"""OCR providers. OCR.space (hosted) is the default; Tesseract runs fully local."""
from __future__ import annotations

import io
import logging

import httpx
from PIL import Image

import config

log = logging.getLogger("dociqen.ocr")

OCR_SPACE_URL = "https://api.ocr.space/parse/image"


class OCRUnavailable(RuntimeError):
    """OCR is not configured or the provider failed."""


def ocr_available() -> bool:
    if config.OCR_PROVIDER == "tesseract":
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False
        return True
    return bool(config.OCR_SPACE_API_KEY)


def _shrink_to_limit(data: bytes, limit: int) -> bytes:
    """Re-encode an image as JPEG below `limit` bytes (OCR.space free tier = 1 MB)."""
    if len(data) <= limit:
        return data
    image = Image.open(io.BytesIO(data))
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    max_side = max(image.size)
    for scale in (1.0, 0.85, 0.7, 0.55, 0.42, 0.32):
        resized = image
        if scale < 1.0:
            resized = image.resize(
                (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                Image.LANCZOS,
            )
        for quality in (80, 65, 50):
            buffer = io.BytesIO()
            resized.save(buffer, format="JPEG", quality=quality, optimize=True)
            if buffer.tell() <= limit:
                return buffer.getvalue()
    raise OCRUnavailable(f"Image could not be reduced below {limit} bytes (side {max_side}px).")


def _ocr_space(data: bytes, filename: str) -> str:
    payload = _shrink_to_limit(data, config.OCR_SPACE_MAX_BYTES)
    is_png = payload[:4] == b"\x89PNG"
    mime = "image/png" if is_png else "image/jpeg"
    name = filename if filename.lower().endswith((".png", ".jpg", ".jpeg")) else "page.jpg"
    try:
        response = httpx.post(
            OCR_SPACE_URL,
            headers={"apikey": config.OCR_SPACE_API_KEY},
            data={
                "language": config.OCR_LANGUAGE,
                "OCREngine": config.OCR_SPACE_ENGINE,
                "isOverlayRequired": "false",
                "scale": "true",
                "detectOrientation": "true",
            },
            files={"file": (name, payload, mime)},
            timeout=httpx.Timeout(60.0, connect=10.0),
        )
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OCRUnavailable(f"OCR.space request failed: {exc}") from exc

    if body.get("IsErroredOnProcessing"):
        message = body.get("ErrorMessage") or body.get("ErrorDetails") or "unknown error"
        if isinstance(message, list):
            message = "; ".join(str(m) for m in message)
        raise OCRUnavailable(f"OCR.space error: {message}")
    results = body.get("ParsedResults") or []
    return "\n".join((r.get("ParsedText") or "") for r in results).strip()


def _tesseract(data: bytes) -> str:
    try:
        import pytesseract
    except ImportError as exc:
        raise OCRUnavailable("pytesseract is not installed (pip install pytesseract).") from exc
    if config.TESSERACT_CMD:
        pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_CMD
    try:
        image = Image.open(io.BytesIO(data))
        return pytesseract.image_to_string(image, lang=config.OCR_LANGUAGE).strip()
    except Exception as exc:  # pytesseract raises several unrelated types
        raise OCRUnavailable(f"Tesseract failed: {exc}") from exc


def ocr_image_bytes(data: bytes, filename: str = "page.jpg") -> str:
    """Return recognised text for an image. Raises OCRUnavailable on any failure."""
    if config.OCR_PROVIDER == "tesseract":
        return _tesseract(data)
    if not config.OCR_SPACE_API_KEY:
        raise OCRUnavailable("OCR is not configured. Set OCR_SPACE_API_KEY in .env.")
    return _ocr_space(data, filename)
