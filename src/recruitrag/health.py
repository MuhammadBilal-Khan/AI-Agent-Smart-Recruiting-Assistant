"""What is wrong right now, for uptime monitors and the worker's own watchdog."""

from __future__ import annotations

import os
import time
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from .storage import RunStore

OVERDUE_SECONDS = 15 * 60


def problems(store: RunStore) -> list[str]:
    """Names of failing parts. Safe to publish: it holds no customer or error details."""
    found = []
    try:
        if store.oldest_due_job_seconds() > OVERDUE_SECONDS:
            found.append("worker")
    except SQLAlchemyError:
        found.append("database")
    marker = os.getenv("BACKUP_MARKER_FILE", "").strip()
    if marker:
        hours = float(os.getenv("BACKUP_INTERVAL_HOURS", "").strip() or 24)
        try:
            age = time.time() - Path(marker).stat().st_mtime
        except OSError:
            found.append("backup")
        else:
            if age > hours * 3600 + 7200:
                found.append("backup")
    return found
