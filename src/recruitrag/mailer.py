"""Outgoing email over an encrypted SMTP connection."""

from __future__ import annotations

import os
import smtplib
import ssl
from contextlib import contextmanager
from email.message import EmailMessage
from email.utils import parseaddr


def email_configured() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip() and os.getenv("SMTP_FROM", "").strip())


def sender_address() -> str:
    return parseaddr(os.environ["SMTP_FROM"])[1]


@contextmanager
def connection():
    """A signed-in connection. Nothing is ever sent without TLS and a valid certificate."""
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "").strip() or "587"), timeout=20) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        if os.getenv("SMTP_USERNAME"):
            smtp.login(os.environ["SMTP_USERNAME"], os.getenv("SMTP_PASSWORD", ""))
        yield smtp


def deliver(message: EmailMessage) -> None:
    with connection() as smtp:
        smtp.send_message(message)
