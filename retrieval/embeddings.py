"""Embedding backends.

hash  (default) - signed feature-hashing of unigrams and bigrams. No model download,
                  tiny memory footprint, deterministic. Retrieval re-weights buckets
                  with a per-thread IDF at query time (see semantic_search.py).
sbert           - dense sentence-transformers vectors (install requirements-semantic.txt).
"""
from __future__ import annotations

import math
import re
import threading
import zlib
from typing import Sequence

import numpy as np

import config

HASH_DIM = 1024
_TOKEN = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = frozenset(
    """a an the and or but if of to in on at by for with from as is are was were be been being it its this that
    these those i you he she we they them his her our your their my me do does did not no so than then there here
    what which who whom how when where why can could should would will shall may might must about into over under
    also just very more most such""".split()
)

_sbert_model = None
_sbert_lock = threading.Lock()


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS and len(t) > 1]


def _hash_vector(text: str) -> np.ndarray:
    tokens = tokenize(text)
    counts: dict[int, float] = {}
    grams = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
    for gram in grams:
        h = zlib.crc32(gram.encode("utf-8"))
        bucket = h % HASH_DIM
        sign = 1.0 if (h >> 31) & 1 else -1.0
        # signed hashing keeps collisions unbiased; bigrams count a bit less
        weight = 0.6 if "_" in gram else 1.0
        counts[bucket] = counts.get(bucket, 0.0) + sign * weight
    vector = np.zeros(HASH_DIM, dtype=np.float32)
    for bucket, value in counts.items():
        # sublinear term frequency, sign preserved
        vector[bucket] = math.copysign(math.log1p(abs(value)), value)
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm else vector


def _get_sbert():
    global _sbert_model
    with _sbert_lock:
        if _sbert_model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError(
                    "EMBEDDING_BACKEND=sbert needs sentence-transformers "
                    "(pip install -r requirements-semantic.txt)."
                ) from exc
            _sbert_model = SentenceTransformer(config.SBERT_MODEL)
        return _sbert_model


def backend_name() -> str:
    return "sbert" if config.EMBEDDING_BACKEND == "sbert" else "hash"


def embed_texts(texts: Sequence[str]) -> np.ndarray:
    """Return an (N, D) float32 matrix of L2-normalised vectors."""
    if backend_name() == "sbert":
        model = _get_sbert()
        vectors = model.encode(
            list(texts), batch_size=32, normalize_embeddings=True, show_progress_bar=False
        )
        return np.asarray(vectors, dtype=np.float32)
    if not texts:
        return np.zeros((0, HASH_DIM), dtype=np.float32)
    return np.vstack([_hash_vector(t) for t in texts]).astype(np.float32)


def embed_query(text: str) -> np.ndarray:
    return embed_texts([text])[0]


def to_bytes(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype=np.float32).tobytes()


def from_bytes(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)
