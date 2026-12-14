"""Turn a job description into scored requirements.

Heuristic parser by default (works offline); optionally refined by an LLM.
"""

from __future__ import annotations

import re

from .models import Requirement
from .skills import extract_skills

_NICE = re.compile(r"nice to have|preferred|bonus|plus|good to have|desirable|optional|advantage", re.I)
_MUST = re.compile(r"requirements?|must|required|qualifications?|what you('|’)ll need|what we('|’)re looking for|you have|skills", re.I)
_RESP = re.compile(r"responsibilit|what you('|’)ll do|you will|the role|about the|duties|benefits|we offer|about us", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•·▪●]|\d+[.)])\s+(.*\S)\s*$")
_MIN_YEARS = re.compile(r"(\d{1,2})\+?\s*(?:years|yrs)", re.I)


def parse_jd(text: str) -> tuple[str, list[Requirement], float]:
    """Return (title, requirements, min_years)."""
    lines = [l for l in text.splitlines()]
    title = next((l.strip().lstrip("#").strip() for l in lines if l.strip()), "Job")
    section = "must"
    reqs: list[Requirement] = []
    seen: set[str] = set()

    for raw in lines[1:]:
        line = raw.strip()
        if not line:
            continue
        m = _BULLET.match(raw)
        is_header = not m and (line.endswith(":") or line.startswith("#") or (len(line.split()) <= 6 and line.istitle()))
        if is_header:
            if _NICE.search(line):
                section = "nice"
            elif _RESP.search(line):
                section = "resp"
            elif _MUST.search(line):
                section = "must"
            continue
        if not m or section == "resp":
            continue
        item = m.group(1).strip()
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        kind = "nice" if (section == "nice" or _NICE.search(item[:40])) else "must"
        reqs.append(Requirement(text=item, kind=kind, skills=extract_skills(item)))

    if not reqs:  # unstructured JD: fall back to its sentences
        for sent in re.split(r"(?<=[.!?])\s+|\n", text):
            sent = sent.strip()
            skills = extract_skills(sent)
            if skills:
                reqs.append(Requirement(text=sent, kind="must", skills=skills))

    years = [int(y) for r in reqs if r.kind == "must" for y in _MIN_YEARS.findall(r.text)]
    return title, reqs, float(max(years)) if years else 0.0


def refine_with_llm(text: str, reqs: list[Requirement], llm) -> list[Requirement]:
    """Optional: let an LLM split compound bullets and re-label must/nice. Falls back silently."""
    try:
        data = llm.json(
            "Extract the hiring requirements from this job description as JSON "
            '{"requirements":[{"text":str,"kind":"must"|"nice"}]}. One atomic requirement each; '
            "skip responsibilities and perks.\n\n" + text
        )
        out = [
            Requirement(text=r["text"], kind="nice" if r.get("kind") == "nice" else "must", skills=extract_skills(r["text"]))
            for r in data.get("requirements", [])
            if r.get("text")
        ]
        return out or reqs
    except Exception:
        return reqs
