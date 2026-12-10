"""Split page text into overlapping, sentence-aware chunks."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

import config

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n{2,}")


@dataclass
class ChunkOut:
    page_number: int
    chunk_index: int
    text: str


def _split_units(text: str, size: int) -> list[str]:
    """Break text into sentence/paragraph units, hard-splitting oversized ones."""
    units: list[str] = []
    for part in _SENTENCE_END.split(text):
        part = part.strip()
        if not part:
            continue
        while len(part) > size:
            cut = part.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            units.append(part[:cut].strip())
            part = part[cut:].strip()
        if part:
            units.append(part)
    return units


def _chunk_text(text: str, size: int, overlap: int) -> list[str]:
    units = _split_units(text, size)
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for unit in units:
        added = len(unit) + (1 if current else 0)
        if current and length + added > size:
            chunks.append(" ".join(current))
            # carry a tail of the previous chunk forward as overlap
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(current):
                if tail_len + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev) + 1
            current = tail
            length = sum(len(u) + 1 for u in current)
            added = len(unit) + (1 if current else 0)
        current.append(unit)
        length += added
    if current:
        chunks.append(" ".join(current))
    return chunks


def chunk_pages(
    pages: Iterable[tuple[int, str]],
    size: int | None = None,
    overlap: int | None = None,
) -> list[ChunkOut]:
    """`pages` is an iterable of (page_number, cleaned_text)."""
    size = size or config.CHUNK_SIZE
    overlap = config.CHUNK_OVERLAP if overlap is None else overlap
    overlap = min(overlap, size // 2)
    out: list[ChunkOut] = []
    index = 0
    for page_number, text in pages:
        for piece in _chunk_text(text, size, overlap):
            if len(piece) < 12:
                continue
            out.append(ChunkOut(page_number=page_number, chunk_index=index, text=piece))
            index += 1
    return out
