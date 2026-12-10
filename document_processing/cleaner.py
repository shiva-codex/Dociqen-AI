"""Text normalisation applied to everything extracted from a document."""
from __future__ import annotations

import re
import unicodedata

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_SOFT_WRAP = re.compile(r"(?<![\n.!?:;])\n(?!\n|\s*[-*•\d])")
_MULTI_SPACE = re.compile(r"[ \t ]{2,}")
_MULTI_BLANK = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    """Normalise unicode, drop control characters, repair hyphenated line
    breaks and soft wraps, and collapse runaway whitespace."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = _SOFT_WRAP.sub(" ", text)
    text = _MULTI_SPACE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _MULTI_BLANK.sub("\n\n", text)
    return text.strip()
