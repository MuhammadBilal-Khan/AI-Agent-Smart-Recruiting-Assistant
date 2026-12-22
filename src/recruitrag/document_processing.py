"""Offline source-linked extraction for candidate documents."""

from __future__ import annotations

from typing import Any

from .skills import estimate_years, extract_skills


def _evidence(text: str, terms: list[str], limit: int = 4) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    folded_terms = [term.casefold() for term in terms]
    for line_number, line in enumerate(text.splitlines(), start=1):
        folded = line.casefold()
        if any(term and term in folded for term in folded_terms):
            excerpt = " ".join(line.split())
            if excerpt:
                evidence.append({
                    "line": line_number,
                    "excerpt": excerpt[:500],
                })
        if len(evidence) >= limit:
            break
    return evidence


def extract_document(text: str) -> dict[str, Any]:
    """Create a reviewable structured extraction with line-linked evidence."""
    skills = extract_skills(text)
    lines = text.splitlines()
    education: list[dict[str, Any]] = []
    experience: list[dict[str, Any]] = []
    education_terms = ("bachelor", "master", "ph.d", "degree", "university", "college")
    experience_terms = ("experience", "engineer", "developer", "analyst", "manager", "consultant")

    for line_number, line in enumerate(lines, start=1):
        excerpt = " ".join(line.split())
        folded = excerpt.casefold()
        if excerpt and any(term in folded for term in education_terms):
            education.append({"line": line_number, "excerpt": excerpt[:500]})
        if excerpt and any(term in folded for term in experience_terms):
            experience.append({"line": line_number, "excerpt": excerpt[:500]})

    return {
        "skills": skills,
        "skills_evidence": _evidence(text, skills),
        "years_experience": estimate_years(text),
        "education": education[:20],
        "experience": experience[:20],
        "review_status": "needs_review",
        "quality": {
            "text_characters": len(text),
            "evidence_count": len(skills),
            "warnings": [] if len(text.strip()) >= 80 else ["Document text is too short for a reliable extraction."],
        },
        "fairness": {
            "identity_fields_excluded": True,
            "protected_attributes_used": False,
            "advisory_only": True,
        },
    }
