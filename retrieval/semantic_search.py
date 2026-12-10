"""Cosine search over the chunks of one conversation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

import config
from . import embeddings


@dataclass
class Hit:
    chunk: Any  # any object with .text .filename .page_number .chunk_index .embedding
    score: float  # cosine similarity, clipped to [0, 1]


def _matrix(chunks: Sequence[Any], dim: int) -> tuple[np.ndarray, list[int]]:
    rows, keep = [], []
    for i, chunk in enumerate(chunks):
        vec = embeddings.from_bytes(chunk.embedding)
        if vec.shape[0] == dim:
            rows.append(vec)
            keep.append(i)
    if not rows:
        return np.zeros((0, dim), dtype=np.float32), []
    return np.vstack(rows), keep


def _normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def score_chunks(query: str, chunks: Sequence[Any]) -> list[Hit]:
    """Score every chunk against the query. Hash embeddings are re-weighted with an
    IDF computed from this thread's own chunks, which sharpens lexical matches."""
    if not chunks:
        return []
    query_vec = embeddings.embed_query(query)
    matrix, keep = _matrix(chunks, query_vec.shape[0])
    if not keep:
        return []

    if embeddings.backend_name() == "hash":
        document_frequency = (matrix != 0).sum(axis=0).astype(np.float32)
        idf = np.log((len(keep) + 1.0) / (document_frequency + 1.0)) + 1.0
        matrix = matrix * idf
        query_vec = query_vec * idf
        matrix = _normalise(matrix)
        norm = np.linalg.norm(query_vec)
        query_vec = query_vec / norm if norm else query_vec

    scores = np.clip(matrix @ query_vec, 0.0, 1.0)
    return [Hit(chunks[i], float(scores[row])) for row, i in enumerate(keep)]


def search(query: str, chunks: Sequence[Any], top_k: int | None = None) -> list[Hit]:
    """Top-k chunks by cosine similarity, best first."""
    top_k = top_k or config.TOP_K
    hits = score_chunks(query, chunks)
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits[:top_k]


def spread(query: str, chunks: Sequence[Any], count: int = 12) -> list[Hit]:
    """Evenly sample chunks in reading order. Used for summaries, where the whole
    document matters more than the few passages closest to the question."""
    hits = score_chunks(query, chunks)
    if len(hits) <= count:
        return sorted(hits, key=lambda h: (h.chunk.filename, h.chunk.chunk_index))
    ordered = sorted(hits, key=lambda h: (h.chunk.filename, h.chunk.chunk_index))
    step = len(ordered) / count
    picked = [ordered[int(i * step)] for i in range(count)]
    return picked
