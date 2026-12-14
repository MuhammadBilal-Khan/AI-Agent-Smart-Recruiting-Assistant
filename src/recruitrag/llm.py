"""Thin optional wrapper around the OpenAI chat API.

Everything in the package works without it. When OPENAI_API_KEY is set it
powers: LLM requirement extraction, written candidate summaries, outreach
drafts and the tool-calling agent.
"""

from __future__ import annotations

import json
import os


class LLM:
    def __init__(self, client=None, model: str | None = None) -> None:
        if client is None:
            from openai import OpenAI

            client = OpenAI()
        self.client = client
        self.model = model or os.getenv("RECRUITRAG_CHAT_MODEL", "gpt-4o-mini")

    def chat(self, messages: list[dict], **kw) -> str:
        r = self.client.chat.completions.create(model=self.model, messages=messages, temperature=0.2, **kw)
        return r.choices[0].message.content or ""

    def json(self, prompt: str) -> dict:
        r = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0,
        )
        return json.loads(r.choices[0].message.content or "{}")


def get_llm() -> LLM | None:
    """An LLM if a key is configured, otherwise None (offline mode)."""
    if not os.getenv("OPENAI_API_KEY"):
        return None
    try:
        return LLM()
    except Exception:
        return None
