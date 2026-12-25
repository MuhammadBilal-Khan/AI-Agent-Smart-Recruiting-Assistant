"""End to end: job description + resumes -> ranked, explained candidates."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from .embeddings import Embedder, get_embedder
from .index import VectorIndex
from .jd import parse_jd, refine_with_llm
from .models import Candidate, CandidateScore, Requirement
from .privacy import extract_contact, find_name, guess_name, redact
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
    requirements_override: list[Requirement] | None = None,
    min_years_override: float | None = None,
) -> ScreeningResult:
    """Rank ``resumes`` ({id: text}) against ``jd_text``.

    ``blind=True`` (default) scores redacted text only: no name, contact
    details, links or gender cues reach the scorer.
    """
    if not resumes:
        raise ValueError("No resumes to screen.")
    title, reqs, min_years = parse_jd(jd_text)
    if requirements_override is not None:
        reqs = requirements_override
    elif llm is not None:
        reqs = refine_with_llm(jd_text, reqs, llm)
    if min_years_override is not None:
        min_years = min_years_override
    if not reqs:
        raise ValueError("Could not find any requirements in the job description. Add bullet points under a 'Requirements' heading.")

    candidates: dict[str, Candidate] = {}
    unsure: list[str] = []
    source_documents = sorted(resumes.items(), key=lambda item: item[0].casefold()) if blind else resumes.items()
    for source_id, raw in source_documents:
        candidate_id = f"candidate_{uuid.uuid4().hex[:8]}" if blind else source_id
        while candidate_id in candidates:
            candidate_id = f"candidate_{uuid.uuid4().hex[:8]}"
        candidate = build_candidate(candidate_id, raw, blind)
        if blind:
            candidate.contact["source_file"] = source_id
            if not find_name(raw)[1]:
                unsure.append(candidate_id)
        candidates[candidate_id] = candidate
    embedder = embedder or get_embedder(backend)
    index = VectorIndex(embedder)
    index.build({cid: c.text for cid, c in candidates.items()}, extra_corpus=[jd_text] + [r.text for r in reqs])

    scores = [score_candidate(c, reqs, index, jd_text, min_years) for c in candidates.values()]
    scores.sort(key=lambda s: (-s.total, s.candidate_id))
    for candidate in candidates.values():
        candidate.raw_text = ""

    notes = []
    if embedder.name == "tfidf":
        notes.append("Scored with the offline TF-IDF backend. Set OPENAI_API_KEY for semantic embeddings.")
    if blind:
        notes.append("Blind screening on: candidate IDs are anonymous and names, contact details, links and gender cues were redacted before scoring.")
    if unsure:
        notes.append(f"Check these resumes: no name could be identified with confidence, so it may still be visible in {', '.join(unsure)}.")
    notes.append("Scores rank candidates for human review; they are not a hiring decision.")
    return ScreeningResult(title, jd_text, reqs, min_years, candidates, scores, index, embedder.name, blind, notes)
