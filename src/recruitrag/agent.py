"""A recruiter-facing agent that answers questions about a screening run using tools.

With an OpenAI key the model decides which tools to call (tool / function
calling) and loops until it has an answer. Without a key, a small rule-based
router calls the same tools, so the feature works offline.

Privacy: tool results contain only redacted resume text and scores, never names,
emails or phone numbers, so nothing identifying is sent to the model.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from .pipeline import ScreeningResult
from .skills import extract_mentions

SYSTEM_PROMPT = (
    "You are a recruiting assistant. Answer only from the screening results returned by your tools; "
    "never invent facts about a candidate. Cite the evidence snippet when you justify a claim. "
    "Candidates are identified by id only. Scores support a human decision; do not make hiring decisions."
)


class RecruiterAgent:
    def __init__(self, result: ScreeningResult, llm=None, max_steps: int = 6) -> None:
        self.result = result
        self.llm = llm
        self.max_steps = max_steps
        self.history: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.tools: dict[str, Callable[..., Any]] = {
            "list_candidates": self.list_candidates,
            "get_candidate": self.get_candidate,
            "search_evidence": self.search_evidence,
            "compare_candidates": self.compare_candidates,
            "who_has_skill": self.who_has_skill,
            "draft_outreach": self.draft_outreach,
        }

    # ------------------------------------------------------------------ tools
    def list_candidates(self, top: int = 10) -> list[dict]:
        """Ranked candidates with score, tier and one-line summary."""
        return [
            {"id": s.candidate_id, "score": round(s.total, 2), "tier": s.tier, "summary": s.summary}
            for s in self.result.top(int(top))
        ]

    def get_candidate(self, candidate_id: str) -> dict:
        """Full explanation for one candidate: score parts, matched evidence, gaps, skills."""
        s = self.result.get(candidate_id)
        if s is None:
            return {"error": f"Unknown candidate {candidate_id!r}", "known": [x.candidate_id for x in self.result.scores]}
        c = self.result.candidates[s.candidate_id]
        return {
            "id": s.candidate_id,
            "score": s.total,
            "tier": s.tier,
            "must_have_score": s.must_score,
            "nice_to_have_score": s.nice_score,
            "overall_fit": s.semantic_score,
            "years_experience": s.years_experience,
            "skills": c.skills,
            "missing_must_have_skills": s.missing_must_skills,
            "strengths": s.strengths,
            "gaps": s.gaps,
        }

    def search_evidence(self, query: str, candidate_id: str | None = None, k: int = 3) -> list[dict]:
        """Find resume passages relevant to a query, optionally for one candidate."""
        cid = None
        if candidate_id:
            s = self.result.get(candidate_id)
            cid = s.candidate_id if s else candidate_id
        hits = self.result.index.search(query, candidate_id=cid, k=int(k))
        return [{"candidate": ch.candidate_id, "passage": ch.text, "similarity": round(sim, 3)} for ch, sim in hits]

    def compare_candidates(self, candidate_a: str, candidate_b: str) -> dict:
        """Side-by-side comparison of two candidates."""
        a, b = self.get_candidate(candidate_a), self.get_candidate(candidate_b)
        if "error" in a or "error" in b:
            return {"error": "Unknown candidate", "a": a.get("error"), "b": b.get("error")}
        sa, sb = set(a["skills"]), set(b["skills"])
        return {
            "a": {k: a[k] for k in ("id", "score", "tier", "years_experience", "missing_must_have_skills")},
            "b": {k: b[k] for k in ("id", "score", "tier", "years_experience", "missing_must_have_skills")},
            "only_a": sorted(sa - sb),
            "only_b": sorted(sb - sa),
            "shared": sorted(sa & sb),
            "higher_score": a["id"] if a["score"] >= b["score"] else b["id"],
        }

    def who_has_skill(self, skill: str) -> dict:
        """Candidates whose resume mentions a skill."""
        wanted = extract_mentions(skill) or [skill.lower().strip()]
        ids = [cid for cid, c in self.result.candidates.items() if all(w in c.skills for w in wanted)]
        ranked = [s.candidate_id for s in self.result.scores if s.candidate_id in ids]
        return {"skill": ", ".join(wanted), "candidates": ranked}

    def draft_outreach(self, candidate_id: str, tone: str = "friendly") -> dict:
        """A short first-contact message. Uses a [Name] placeholder; fill it in before sending."""
        s = self.result.get(candidate_id)
        if s is None:
            return {"error": f"Unknown candidate {candidate_id!r}"}
        strong = [m for m in s.matches if m.score >= 0.6 and m.skills_found][:2]
        generic = {"python", "git", "llm"}
        found = sorted({sk for m in strong for sk in m.skills_found}, key=lambda k: (k in generic, k))[:3]
        hook = (", ".join(found[:-1]) + " and " + found[-1]) if len(found) > 1 else (found[0] if found else "your background")
        warm = "I came across your profile" if tone != "formal" else "I am writing regarding your profile"
        body = (
            f"Hi [Name],\n\n{warm} and was impressed by your experience with {hook}. "
            f"We are hiring for {self.result.job_title} and think you could be a strong fit. "
            "Would you be open to a short call this week to talk about the role?\n\nBest regards,\n[Your name]"
        )
        return {"candidate": s.candidate_id, "draft": body}

    # ----------------------------------------------------------- tool schemas
    def schemas(self) -> list[dict]:
        def fn(name: str, desc: str, props: dict, req: list[str]) -> dict:
            return {
                "type": "function",
                "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}},
            }

        s, i = {"type": "string"}, {"type": "integer"}
        return [
            fn("list_candidates", "List ranked candidates with scores and summaries.", {"top": i}, []),
            fn("get_candidate", "Detailed score breakdown, evidence and gaps for one candidate.", {"candidate_id": s}, ["candidate_id"]),
            fn("search_evidence", "Search resumes for passages relevant to a query.", {"query": s, "candidate_id": s, "k": i}, ["query"]),
            fn("compare_candidates", "Compare two candidates.", {"candidate_a": s, "candidate_b": s}, ["candidate_a", "candidate_b"]),
            fn("who_has_skill", "List candidates who mention a skill.", {"skill": s}, ["skill"]),
            fn("draft_outreach", "Draft a first-contact message for a candidate.", {"candidate_id": s, "tone": s}, ["candidate_id"]),
        ]

    def call_tool(self, name: str, arguments: dict | str) -> Any:
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except json.JSONDecodeError:
                return {"error": "Invalid JSON arguments"}
        fn = self.tools.get(name)
        if fn is None:
            return {"error": f"Unknown tool {name!r}"}
        try:
            return fn(**arguments)
        except TypeError as e:
            return {"error": f"Bad arguments for {name}: {e}"}

    # -------------------------------------------------------------------- ask
    def ask(self, question: str) -> str:
        return self._ask_llm(question) if self.llm is not None else self._ask_offline(question)

    def _ask_llm(self, question: str) -> str:
        self.history.append({"role": "user", "content": question})
        client, model = self.llm.client, self.llm.model
        for _ in range(self.max_steps):
            resp = client.chat.completions.create(model=model, messages=self.history, tools=self.schemas(), temperature=0.2)
            msg = resp.choices[0].message
            calls = getattr(msg, "tool_calls", None) or []
            if not calls:
                answer = msg.content or ""
                self.history.append({"role": "assistant", "content": answer})
                return answer
            self.history.append(
                {
                    "role": "assistant",
                    "content": msg.content,
                    "tool_calls": [
                        {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
                        for c in calls
                    ],
                }
            )
            for c in calls:
                out = self.call_tool(c.function.name, c.function.arguments)
                self.history.append({"role": "tool", "tool_call_id": c.id, "content": json.dumps(out, default=str)})
        return "I could not finish within the step limit. Try a more specific question."

    # offline router --------------------------------------------------------
    def _find_ids(self, text: str) -> list[str]:
        t = text.lower()
        return [s.candidate_id for s in self.result.scores if s.candidate_id.lower() in t or any(p in t for p in s.candidate_id.lower().split("_") if len(p) > 3)]

    def _ask_offline(self, question: str) -> str:
        q = question.lower().strip()
        ids = self._find_ids(q)
        if m := re.search(r"top\s+(\d+)|best\s+(\d+)|shortlist(?:\s+(\d+))?", q):
            n = int(next((g for g in m.groups() if g), 3))
            rows = self.list_candidates(n)
            return "\n".join(f"{i}. {r['id']} — {r['score']:.0%} ({r['tier']}). {r['summary']}" for i, r in enumerate(rows, 1))
        if "compare" in q and len(ids) >= 2:
            d = self.compare_candidates(ids[0], ids[1])
            return (
                f"{d['a']['id']} {d['a']['score']:.0%} ({d['a']['tier']}) vs {d['b']['id']} {d['b']['score']:.0%} ({d['b']['tier']}).\n"
                f"Only {d['a']['id']}: {', '.join(d['only_a']) or 'none'}\nOnly {d['b']['id']}: {', '.join(d['only_b']) or 'none'}\n"
                f"Higher score: {d['higher_score']}."
            )
        if m := re.search(r"who (?:has|knows|uses|can|is good at|mentions)\s+(.+?)\??$", q):
            d = self.who_has_skill(m.group(1))
            return f"Mention of {d['skill']}: " + (", ".join(d["candidates"]) or "nobody.")
        if any(w in q for w in ("email", "outreach", "message", "draft")) and ids:
            return self.draft_outreach(ids[0])["draft"]
        if ids and any(w in q for w in ("why", "show", "tell", "explain", "about", "detail", "gap", "strength", "weak")):
            d = self.get_candidate(ids[0])
            lines = [f"{d['id']}: {d['score']:.0%} ({d['tier']}), ~{d['years_experience']:g} yrs experience."]
            lines += [f"+ {x}" for x in d["strengths"]] or ["+ (no strong matches)"]
            lines += [f"- {x}" for x in d["gaps"]]
            return "\n".join(lines)
        if m := re.search(r"(?:find|search|evidence|mention)\s+(.+)", q):
            hits = self.search_evidence(m.group(1), ids[0] if ids else None, 3)
            return "\n".join(f"[{h['candidate']}] {h['passage']}" for h in hits) or "No matches."
        return (
            "Try: 'top 3', 'why aisha_rahman', 'compare aisha_rahman and zainab_ali', "
            "'who has langgraph', 'find tool calling', or 'draft email to mariam_khan'."
        )
