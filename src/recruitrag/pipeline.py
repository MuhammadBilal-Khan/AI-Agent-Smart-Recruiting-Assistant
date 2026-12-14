"""End to end: job description + resumes -> ranked, explained candidates."""

from __future__ import annotations

from dataclasses import dataclass, field

from .embeddings import Embedder, get_embedder
from .index import VectorIndex
from .jd import parse_jd, refine_with_llm
from .models import Candidate, CandidateScore, Requirement
from .privacy import extract_contact, guess_name, redact
from .scoring import score_candidate
from .skills import estimate_years, extract_skills


@dataclass
class ScreeningResult:
    job_title: str
    jd_text: str
    requirements: list[Requirement]
    min_years: float
    candidates: dict[str, Candidate]
    scores: list[CandidateScore]            # sorted best first
    index: VectorIndex
    backend: str
    blind: bool = True
    notes: list[str] = field(default_factory=list)

    def get(self, candidate_id: str) -> CandidateScore | None:
        key = candidate_id.lower().strip()
        for s in self.scores:
            if s.candidate_id.lower() == key:
                return s
        # allow partial matches like "sara" for "sara_ahmed"
        hits = [s for s in self.scores if key in s.candidate_id.lower()]
        return hits[0] if len(hits) == 1 else None

    def top(self, n: int = 5) -> list[CandidateScore]:
        return self.scores[:n]


def build_candidate(cid: str, raw: str, blind: bool = True) -> Candidate:
    name = guess_name(raw)
    text = redact(raw, name) if blind else raw
    return Candidate(
        id=cid,
        raw_text=raw,
        text=text,
        skills=extract_skills(text),
        years_experience=estimate_years(text),
        contact=extract_contact(raw),
    )


def screen(
    jd_text: str,
    resumes: dict[str, str],
    backend: str | None = None,
    llm=None,
    blind: bool = True,
    embedder: Embedder | None = None,
) -> ScreeningResult:
    """Rank ``resumes`` ({id: text}) against ``jd_text``.

    ``blind=True`` (default) scores redacted text only: no name, contact
    details, links or gender cues reach the scorer.
    """
    if not resumes:
        raise ValueError("No resumes to screen.")
    title, reqs, min_years = parse_jd(jd_text)
    if llm is not None:
        reqs = refine_with_llm(jd_text, reqs, llm)
    if not reqs:
        raise ValueError("Could not find any requirements in the job description. Add bullet points under a 'Requirements' heading.")

    candidates = {cid: build_candidate(cid, raw, blind) for cid, raw in resumes.items()}
    embedder = embedder or get_embedder(backend)
    index = VectorIndex(embedder)
    index.build({cid: c.text for cid, c in candidates.items()}, extra_corpus=[jd_text] + [r.text for r in reqs])

    scores = [score_candidate(c, reqs, index, jd_text, min_years) for c in candidates.values()]
    scores.sort(key=lambda s: (-s.total, s.candidate_id))

    notes = []
    if embedder.name == "tfidf":
        notes.append("Scored with the offline TF-IDF backend. Set OPENAI_API_KEY for semantic embeddings.")
    if blind:
        notes.append("Blind screening on: names, contact details, links and gender cues were redacted before scoring.")
    notes.append("Scores rank candidates for human review; they are not a hiring decision.")
    return ScreeningResult(title, jd_text, reqs, min_years, candidates, scores, index, embedder.name, blind, notes)
