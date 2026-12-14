"""Chunk resumes and search them by cosine similarity (in-memory vector store)."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from .embeddings import Embedder


@dataclass
class Chunk:
    candidate_id: str
    text: str


def _is_header(line: str) -> bool:
    """Section titles such as SKILLS or "Work Experience" carry no evidence."""
    words = line.split()
    return len(words) <= 3 and not any(ch.isdigit() for ch in line) and line.upper() == line


def chunk_text(text: str, max_words: int = 60) -> list[str]:
    """Split on bullets / lines first, then pack short lines together.

    Resume bullets are the natural unit of evidence, so chunks stay small and
    quotable; very long lines are split by sentence.
    """
    pieces: list[str] = []
    for line in re.split(r"\n+", text):
        line = re.sub(r"^[\s•\-\*·▪●]+", "", line).strip()
        if not line:
            continue
        if _is_header(line):
            continue
        if len(line.split()) > max_words:
            pieces.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip())
        else:
            pieces.append(line)
    chunks: list[str] = []
    buf: list[str] = []
    count = 0
    for p in pieces:
        n = len(p.split())
        if n >= 8:  # substantial on its own; keep any short lead-in (e.g. a job title) as context
            chunks.append(" ".join(buf + [p]))
            buf, count = [], 0
        else:  # short header-ish line: glue to neighbours
            buf.append(p)
            count += n
            if count >= 12:
                chunks.append(" ".join(buf))
                buf, count = [], 0
    if buf:
        chunks.append(" ".join(buf))
    return chunks


def is_list_like(text: str) -> bool:
    """A bare comma-separated skills list: mentions tools but proves little."""
    return text.count(",") >= 5 and "." not in text.rstrip(".") and len(text.split()) <= 45


class VectorIndex:
    def __init__(self, embedder: Embedder) -> None:
        self.embedder = embedder
        self.chunks: list[Chunk] = []
        self.matrix = np.zeros((0, 1), dtype=np.float32)
        self._listy: list[bool] = []

    def build(self, docs: dict[str, str], extra_corpus: list[str] | None = None) -> None:
        self.chunks = [Chunk(cid, c) for cid, text in docs.items() for c in chunk_text(text)]
        self._listy = [is_list_like(c.text) for c in self.chunks]
        corpus = [c.text for c in self.chunks] + (extra_corpus or [])
        self.embedder.fit(corpus)
        self.matrix = self.embedder.encode([c.text for c in self.chunks]) if self.chunks else self.matrix

    def search(self, query: str, candidate_id: str | None = None, k: int = 3) -> list[tuple[Chunk, float]]:
        if not self.chunks:
            return []
        q = self.embedder.encode([query])[0]
        sims = self.matrix @ q
        # Evidence from real bullets beats a skills list, so down-rank the latter.
        sims = sims * np.array([0.7 if self._listy[i] else 1.0 for i in range(len(self.chunks))], dtype=np.float32)
        order = np.argsort(-sims)
        hits: list[tuple[Chunk, float]] = []
        for i in order:
            if candidate_id is None or self.chunks[i].candidate_id == candidate_id:
                hits.append((self.chunks[i], float(sims[i])))
                if len(hits) == k:
                    break
        return hits
