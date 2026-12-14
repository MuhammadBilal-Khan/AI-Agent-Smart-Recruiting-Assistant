"""Embedding backends.

* ``TfidfEmbedder``  - offline, no API key, deterministic. Used by default and in tests.
* ``OpenAIEmbedder`` - semantic embeddings via the OpenAI API (set OPENAI_API_KEY).

Both expose the same interface so the rest of the pipeline does not care.
Cosine similarities are calibrated per backend (``lo``/``hi``) so a similarity
of ``hi`` counts as a full match and ``lo`` or below as no evidence.
"""

from __future__ import annotations

import os
from typing import Protocol

import numpy as np


class Embedder(Protocol):
    name: str
    lo: float
    hi: float

    def fit(self, texts: list[str]) -> None: ...
    def encode(self, texts: list[str]) -> np.ndarray: ...


def _normalise(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class TfidfEmbedder:
    name = "tfidf"
    lo, hi = 0.03, 0.30

    def __init__(self) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer

        self._vec = TfidfVectorizer(
            lowercase=True,
            ngram_range=(1, 2),
            sublinear_tf=True,
            stop_words="english",
            token_pattern=r"(?u)\b[\w+#./-]*[A-Za-z][\w+#./-]*\b",
        )
        self._fitted = False

    def fit(self, texts: list[str]) -> None:
        self._vec.fit(texts)
        self._fitted = True

    def encode(self, texts: list[str]) -> np.ndarray:
        if not self._fitted:
            self.fit(texts)
        return _normalise(self._vec.transform(texts).toarray().astype(np.float32))


class OpenAIEmbedder:
    name = "openai"
    lo, hi = 0.20, 0.60

    def __init__(self, model: str | None = None, client=None) -> None:
        self.model = model or os.getenv("RECRUITRAG_EMBED_MODEL", "text-embedding-3-small")
        if client is None:
            from openai import OpenAI

            client = OpenAI()
        self._client = client

    def fit(self, texts: list[str]) -> None:  # nothing to fit
        return None

    def encode(self, texts: list[str]) -> np.ndarray:
        out: list[list[float]] = []
        for i in range(0, len(texts), 96):
            batch = [t if t.strip() else " " for t in texts[i : i + 96]]
            resp = self._client.embeddings.create(model=self.model, input=batch)
            out.extend(d.embedding for d in resp.data)
        return _normalise(np.array(out, dtype=np.float32))


def get_embedder(backend: str | None = None) -> Embedder:
    """``backend``: "tfidf", "openai" or None (auto: OpenAI if a key is set, else TF-IDF)."""
    backend = (backend or os.getenv("RECRUITRAG_BACKEND") or "auto").lower()
    if backend == "auto":
        backend = "openai" if os.getenv("OPENAI_API_KEY") else "tfidf"
    if backend == "openai":
        return OpenAIEmbedder()
    if backend == "tfidf":
        return TfidfEmbedder()
    raise ValueError(f"Unknown backend {backend!r}; use 'tfidf' or 'openai'.")
