"""Hybrid, explainable scoring.

For each candidate:
  requirement score = 0.7 * skill coverage + 0.3 * retrieval evidence   (if the requirement names skills)
                    = retrieval evidence                                   (otherwise)
                    = years shown / years asked, at most 1             (if it only names a length of time)
  total = 0.55 * must + 0.15 * nice + 0.20 * overall semantic fit + 0.10 * experience

Every number traces back to a resume snippet or a named skill, so a recruiter
can see *why* a candidate ranked where they did.
"""

from __future__ import annotations

import re

import numpy as np

from .embeddings import Embedder
from .index import VectorIndex
from .models import Candidate, CandidateScore, Requirement, RequirementMatch

W_MUST, W_NICE, W_SEM, W_EXP = 0.55, 0.15, 0.20, 0.10
STRONG, POSSIBLE = 0.72, 0.55
ALT_WORDS = re.compile(r"\bor\b|such as|for example|e\.g\.|\blike\b", re.I)

# A requirement that only names a length of time, such as "2+ years of experience".
YEARS_ONLY = re.compile(
    r"\s*(?:at least|minimum(?: of)?|over|more than)?\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)['’]?"
    r"(?:\s+of)?(?:\s+(?:relevant|professional|work|working|industry|prior|previous|similar))*(?:\s+experience)?\s*\.?\s*", re.I)


def _calibrate(sim: float, e: Embedder) -> float:
    return float(np.clip((sim - e.lo) / (e.hi - e.lo), 0.0, 1.0))


def _snippet(text: str, limit: int = 220) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def match_requirement(req: Requirement, cand: Candidate, index: VectorIndex) -> RequirementMatch:
    if duration := YEARS_ONLY.fullmatch(req.text):
        # Compare the dates. Similar wording says nothing about how long someone has worked.
        years = cand.years_experience
        return RequirementMatch(
            requirement=req.text, kind=req.kind, score=round(experience_score(years, float(duration.group(1))), 3),
            skills_found=[], skills_missing=[], similarity=0.0,
            evidence=f"The dates in the resume add up to about {years:g} years." if years else "")
    hits = index.search(req.text, candidate_id=cand.id, k=1)
    chunk, sim = (hits[0][0].text, hits[0][1]) if hits else ("", 0.0)
    evidence_score = _calibrate(sim, index.embedder)
    found = [s for s in req.skills if s in cand.skills]
    missing = [s for s in req.skills if s not in cand.skills]
    # "X or Y", "such as X, Y", "for example X": any one of them satisfies the requirement
    alternatives = bool(ALT_WORDS.search(req.text))
    if alternatives and found:
        missing = []
    if req.skills:
        coverage = 1.0 if (alternatives and found) else len(found) / len(req.skills)
        score = 0.7 * coverage + 0.3 * evidence_score
    else:
        score = evidence_score
    return RequirementMatch(
        requirement=req.text,
        kind=req.kind,
        score=round(float(score), 3),
        skills_found=found,
        skills_missing=missing,
        evidence=_snippet(chunk) if evidence_score > 0 else "",
        similarity=round(sim, 3),
    )


def experience_score(years: float, min_years: float) -> float:
    if min_years <= 0:
        return 1.0  # no stated requirement: do not penalise
    return float(min(1.0, years / min_years))


def score_candidate(
    cand: Candidate,
    reqs: list[Requirement],
    index: VectorIndex,
    jd_text: str,
    min_years: float = 0.0,
) -> CandidateScore:
    matches = [match_requirement(r, cand, index) for r in reqs]
    must = [m for m in matches if m.kind == "must"]
    nice = [m for m in matches if m.kind == "nice"]
    must_score = float(np.mean([m.score for m in must])) if must else 0.0
    nice_score = float(np.mean([m.score for m in nice])) if nice else 0.0

    e = index.embedder
    vecs = e.encode([jd_text[:6000], cand.text[:6000]])
    semantic = _calibrate(float(vecs[0] @ vecs[1]), e)
    exp = experience_score(cand.years_experience, min_years)

    w_must, w_nice = (W_MUST, W_NICE) if nice else (W_MUST + W_NICE, 0.0)
    total = w_must * must_score + w_nice * nice_score + W_SEM * semantic + W_EXP * exp

    must_skills = list(dict.fromkeys(s for m in must for s in (m.skills_found + m.skills_missing)))
    missing = list(dict.fromkeys(s for m in must for s in m.skills_missing))

    tier = "Strong" if total >= STRONG else "Possible" if total >= POSSIBLE else "Weak"
    if tier == "Strong" and must_skills and len(missing) / len(must_skills) > 0.5:
        tier = "Possible"  # too many hard gaps to call strong

    strengths = [
        f"{m.requirement} — evidence: “{m.evidence}”" if m.evidence else m.requirement
        for m in sorted(matches, key=lambda m: -m.score)
        if m.score >= 0.6
    ][:4]
    gaps = [
        f"{m.requirement}" + (f" (missing: {', '.join(m.skills_missing)})" if m.skills_missing else " (little evidence)")
        for m in matches
        if m.kind == "must" and m.score < 0.4
    ]
    if min_years and cand.years_experience < min_years:
        shown = f"resume shows about {cand.years_experience:g}" if cand.years_experience else "no dated experience was found"
        gaps.append(f"Asks for {min_years:g}+ years; {shown}")

    total = round(float(total), 2)
    summary = (
        f"{tier} fit ({total:.0%}). Good evidence for {len(must) - len(gaps_must(must))} of {len(must)} must-have requirements"
        + (f"; no evidence of: {', '.join(missing)}" if missing else "; no must-have skills missing")
        + "."
    )
    return CandidateScore(
        candidate_id=cand.id,
        total=total,
        tier=tier,
        must_score=round(must_score, 3),
        nice_score=round(nice_score, 3),
        semantic_score=round(semantic, 3),
        experience_score=round(exp, 3),
        years_experience=cand.years_experience,
        matches=matches,
        missing_must_skills=missing,
        strengths=strengths,
        gaps=gaps,
        summary=summary,
    )


def gaps_must(must: list[RequirementMatch]) -> list[RequirementMatch]:
    return [m for m in must if m.score < 0.4]
