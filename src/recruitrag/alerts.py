"""Tell the operator when something breaks, without including applicant data.

An alert names the service, the kind of error, and the line of code. It never
includes an error's message, because those can quote names, emails, or file text.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import traceback
import urllib.request
from email.message import EmailMessage

from . import mailer

log = logging.getLogger(__name__)
REPEAT_SECONDS = 3600
_sent: dict[str, float] = {}
_lock = threading.Lock()


def where(error: BaseException) -> str:
    """The error type and the last line of this project's code that it passed through."""
    frames = traceback.extract_tb(error.__traceback__)
    ours = [frame for frame in frames if "recruitrag" in frame.filename.replace("\\", "/").split("/")[-2:-1]] or frames
    if not ours:
        return type(error).__name__
    return f"{type(error).__name__} at {os.path.basename(ours[-1].filename)}:{ours[-1].lineno}"


def trace(error: BaseException) -> str:
    """The code path of an error without its message, for logs."""
    return "".join(traceback.format_tb(error.__traceback__))


def configured() -> bool:
    return bool(os.getenv("ALERT_WEBHOOK_URL", "").strip()
                or (os.getenv("ALERT_EMAIL", "").strip() and mailer.email_configured()))


def send(text: str) -> bool:
    """Deliver to every configured channel; True when at least one accepted it."""
    delivered = False
    webhook, address = os.getenv("ALERT_WEBHOOK_URL", "").strip(), os.getenv("ALERT_EMAIL", "").strip()
    if webhook:
        try:
            # Slack and Teams read "text"; Discord reads "content".
            request = urllib.request.Request(webhook, json.dumps({"text": text, "content": text}).encode(),
                                             {"Content-Type": "application/json", "User-Agent": "RecruitRAG"})
            with urllib.request.urlopen(request, timeout=10):
                delivered = True
        except (OSError, ValueError) as error:
            log.error("The alert webhook failed: %s", type(error).__name__)
    if address and mailer.email_configured():
        try:
            message = EmailMessage()
            message["From"], message["To"] = os.environ["SMTP_FROM"], address
            message["Subject"] = "RecruitRAG needs attention"
            message.set_content(text)
            mailer.deliver(message)
            delivered = True
        except (OSError, ValueError) as error:  # smtplib errors are OSErrors
            log.error("The alert email failed: %s", type(error).__name__)
    return delivered


def alert(service: str, problem: str) -> None:
    """Report a problem in the background, at most once an hour for the same problem."""
    text = f"RecruitRAG {service}: {problem}"
    log.error("alert %s", text)
    if not configured():
        return
    now = time.monotonic()
    with _lock:
        if now - _sent.get(text, -REPEAT_SECONDS) < REPEAT_SECONDS:
            return
        _sent[text] = now

    def deliver() -> None:
        if not send(text):
            with _lock:
                _sent.pop(text, None)  # try again the next time it happens

    threading.Thread(target=deliver, name="alert", daemon=True).start()
