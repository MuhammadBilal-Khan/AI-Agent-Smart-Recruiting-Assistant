"""Export a screening run as CSV, JSON, Markdown or a standalone HTML report."""

from __future__ import annotations

import csv
import html
import json
import re
from pathlib import Path

from .pipeline import ScreeningResult


def rows(result: ScreeningResult, include_contact: bool = False) -> list[dict]:
    out = []
    for rank, s in enumerate(result.scores, 1):
        c = result.candidates[s.candidate_id]
        row = {
            "rank": rank,
            "candidate": s.candidate_id,
            "score": round(s.total * 100),
            "tier": s.tier,
            "must_have": round(s.must_score * 100),
            "nice_to_have": round(s.nice_score * 100),
            "overall_fit": round(s.semantic_score * 100),
            "years_experience": s.years_experience,
            "missing_must_have_skills": "; ".join(s.missing_must_skills),
            "summary": s.summary,
        }
        if include_contact:
            row.update(
                {
                    "name": c.contact.get("name", ""),
                    "email": c.contact.get("email", ""),
                    "phone": c.contact.get("phone", ""),
                }
            )
        out.append(row)
    return out


_FORMULA = re.compile("^[\\s\u200b-\u200f\u2060\ufeff]*[=+@\uff1d\uff0b\uff0d\uff20-]")


def csv_safe(value):
    """Resume-derived text must not run as a formula when a spreadsheet opens the export."""
    return "'" + value if isinstance(value, str) and _FORMULA.match(value) else value


def to_csv(result: ScreeningResult, path: str | Path, include_contact: bool = False) -> Path:
    data = rows(result, include_contact)
    p = Path(path)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
        w.writeheader()
        w.writerows({key: csv_safe(value) for key, value in row.items()} for row in data)
    return p


def to_json(result: ScreeningResult, path: str | Path) -> Path:
    payload = {
        "job_title": result.job_title,
        "backend": result.backend,
        "blind": result.blind,
        "requirements": [{"text": r.text, "kind": r.kind, "skills": r.skills} for r in result.requirements],
        "candidates": [s.to_dict() for s in result.scores],
        "notes": result.notes,
    }
    p = Path(path)
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def to_markdown(result: ScreeningResult, top: int | None = None) -> str:
    scores = result.scores[:top] if top else result.scores
    lines = [f"# Screening report: {result.job_title}", ""]
    lines += [f"_{n}_" for n in result.notes] + ["", "| # | Candidate | Score | Tier | Missing must-have skills |", "|---|---|---|---|---|"]
    for i, s in enumerate(scores, 1):
        lines.append(f"| {i} | {s.candidate_id} | {s.total:.0%} | {s.tier} | {', '.join(s.missing_must_skills) or '—'} |")
    for s in scores:
        lines += ["", f"## {s.candidate_id} — {s.total:.0%} ({s.tier})", s.summary, ""]
        lines += [f"- ✅ {x}" for x in s.strengths] + [f"- ⚠️ {x}" for x in s.gaps]
    return "\n".join(lines) + "\n"


_TIER_COLOR = {"Strong": "#1a7f4b", "Possible": "#b7791f", "Weak": "#b83232"}


def to_html(result: ScreeningResult, path: str | Path | None = None) -> str:
    e = html.escape
    cards = []
    for rank, s in enumerate(result.scores, 1):
        color = _TIER_COLOR[s.tier]
        good = "".join(f"<li>{e(x)}</li>" for x in s.strengths) or "<li>No strong matches</li>"
        bad = "".join(f"<li>{e(x)}</li>" for x in s.gaps) or "<li>None</li>"
        cards.append(
            f"""<section class="card"><header><span class="rank">#{rank}</span><h2>{e(s.candidate_id)}</h2>
<span class="pill" style="background:{color}">{e(s.tier)} · {s.total:.0%}</span></header>
<div class="bar"><i style="width:{s.total*100:.0f}%;background:{color}"></i></div>
<p class="meta">Must-have {s.must_score:.0%} · Nice-to-have {s.nice_score:.0%} · Overall fit {s.semantic_score:.0%} · ~{s.years_experience:g} yrs</p>
<p>{e(s.summary)}</p><h3>Strengths</h3><ul>{good}</ul><h3>Gaps</h3><ul>{bad}</ul></section>"""
        )
    notes = "".join(f"<li>{e(n)}</li>" for n in result.notes)
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Screening report: {e(result.job_title)}</title><style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1b1f24;background:#f6f7f9}}
.card{{background:#fff;border:1px solid #e3e6ea;border-radius:10px;padding:1rem 1.2rem;margin:1rem 0}}
header{{display:flex;align-items:center;gap:.7rem}} h2{{margin:0;font-size:1.1rem;flex:1}} h3{{font-size:.85rem;text-transform:uppercase;letter-spacing:.05em;color:#555;margin:.8rem 0 .2rem}}
.rank{{color:#777;font-weight:600}} .pill{{color:#fff;border-radius:99px;padding:.15rem .7rem;font-size:.85rem}}
.bar{{height:6px;background:#eceff3;border-radius:3px;margin:.6rem 0}} .bar i{{display:block;height:100%;border-radius:3px}}
.meta{{color:#666;font-size:.85rem;margin:.2rem 0}} ul{{margin:.2rem 0 0 1.2rem;padding:0}} .notes{{font-size:.85rem;color:#555}}
</style></head><body><h1>Screening report</h1><p><b>{e(result.job_title)}</b> · {len(result.scores)} candidates</p>
<ul class="notes">{notes}</ul>{''.join(cards)}</body></html>"""
    if path:
        Path(path).write_text(doc, encoding="utf-8")
    return doc
