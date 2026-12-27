"""Startup checks shared by the API and the worker, free of web framework imports."""

from __future__ import annotations

import os
import re


def validate_public_url() -> None:
    """Candidates receive links to this address, so production refuses to start without a real one."""
    if os.getenv("RECRUITRAG_ENV", "development").lower() in {"development", "test"}:
        return
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?/?", os.getenv("RECRUITRAG_WEB_URL", "").strip()):
        raise RuntimeError("RECRUITRAG_WEB_URL must be the public https:// address of the workspace outside development.")
