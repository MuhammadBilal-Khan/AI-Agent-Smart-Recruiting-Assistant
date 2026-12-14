"""Plain data containers shared across the package."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class Candidate:
    id: str                      # stable id, e.g. file stem
    raw_text: str                # original text (kept only in memory, never scored directly)
    text: str                    # redacted text used for scoring (blind screening)
    skills: list[str] = field(default_factory=list)
    years_experience: float = 0.0
    contact: dict[str, str] = field(default_factory=dict)  # email / phone / links, for the recruiter only


@dataclass
class Requirement:
    text: str
    kind: str                    # "must" or "nice"
    skills: list[str] = field(default_factory=list)


@dataclass
class RequirementMatch:
    requirement: str
    kind: str
    score: float                 # 0..1
    skills_found: list[str]
    skills_missing: list[str]
    evidence: str                # best matching resume snippet (empty if none)
    similarity: float            # raw cosine similarity of the best snippet


@dataclass
class CandidateScore:
    candidate_id: str
    total: float                 # 0..1
    tier: str                    # "Strong" | "Possible" | "Weak"
    must_score: float
    nice_score: float
    semantic_score: float
    experience_score: float
    years_experience: float
    matches: list[RequirementMatch]
    missing_must_skills: list[str]
    strengths: list[str]
    gaps: list[str]
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
