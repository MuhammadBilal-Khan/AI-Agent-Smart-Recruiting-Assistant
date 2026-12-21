"""Blind screening: pull out contact details, then redact identity signals.

The scorer only ever sees the redacted text, so name, gender cues, contact
details and links cannot influence a ranking. Contact info is kept separately
so a recruiter can still reach out after shortlisting.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from typing import Any

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{8,}\d)(?!\w)")
URL = re.compile(r"(?:https?://|www\.)\S+|(?:linkedin|github)\.com/\S+", re.I)
PRONOUNS = re.compile(r"\b(he|him|his|she|her|hers|mr|mrs|ms|miss)\b\.?", re.I)
# Fields that tend to carry protected attributes and are irrelevant to skills.
SENSITIVE_LINE = re.compile(
    r"^\s*(date of birth|dob|age|gender|sex|marital status|religion|nationality|father'?s name)\b.*$",
    re.I | re.M,
)


def identity_key_hash(email: str) -> str:
    normalized_email = email.strip().casefold()
    if not normalized_email:
        raise ValueError("An email address is required to resolve candidate duplicates.")
    encryption_key = os.getenv("DATA_ENCRYPTION_KEY")
    if not encryption_key:
        if os.getenv("RECRUITRAG_ENV", "development").lower() not in {"development", "test"}:
            raise RuntimeError("DATA_ENCRYPTION_KEY is required to resolve candidate duplicates.")
        encryption_key = "recruitrag-development-only"
    lookup_key = hmac.new(
        encryption_key.encode("utf-8"),
        b"recruitrag:candidate-email-lookup:v1",
        hashlib.sha256,
    ).digest()
    return hmac.new(lookup_key, normalized_email.encode("utf-8"), hashlib.sha256).hexdigest()


def extract_contact(text: str) -> dict[str, str]:
    contact: dict[str, str] = {}
    name = guess_name(text)
    if name:
        contact["name"] = name
    m = EMAIL.search(text)
    if m:
        contact["email"] = m.group(0)
    m = PHONE.search(text)
    if m:
        contact["phone"] = m.group(0).strip()
    links = URL.findall(text)
    if links:
        contact["links"] = ", ".join(dict.fromkeys(l.rstrip(".,);") for l in links))
    return contact


def guess_name(text: str) -> str:
    """The first short, non-contact line is almost always the name."""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if EMAIL.search(line) or URL.search(line) or any(ch.isdigit() for ch in line):
            continue
        if 1 <= len(line.split()) <= 5:
            return line
        break
    return ""


def redact(text: str, name: str = "") -> str:
    out = SENSITIVE_LINE.sub("", text)
    out = EMAIL.sub("[email]", out)
    out = URL.sub("[link]", out)
    out = PHONE.sub("[phone]", out)
    if name:
        for part in sorted({name, *name.split()}, key=len, reverse=True):
            if len(part) > 1:  # case-sensitive so a name like "Will" does not wipe the word "will"
                out = re.sub(rf"\b{re.escape(part)}\b", "[name]", out)
    out = PRONOUNS.sub("[they]", out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def protect_payload(payload: dict[str, Any], key: str | None = None) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    encryption_key = key or os.getenv("DATA_ENCRYPTION_KEY")
    if encryption_key:
        from cryptography.fernet import Fernet

        return Fernet(encryption_key.encode("ascii")).encrypt(serialized).decode("ascii")
    if os.getenv("RECRUITRAG_ENV", "development").lower() in {"development", "test"}:
        return "dev:" + serialized.decode("utf-8")
    raise RuntimeError("DATA_ENCRYPTION_KEY is required outside development.")


def unprotect_payload(ciphertext: str, key: str | None = None) -> dict[str, Any]:
    if ciphertext.startswith("dev:"):
        if os.getenv("RECRUITRAG_ENV", "development").lower() not in {"development", "test"}:
            raise ValueError("Unencrypted development records cannot be read outside development.")
        serialized = ciphertext[4:].encode("utf-8")
    else:
        encryption_key = key or os.getenv("DATA_ENCRYPTION_KEY")
        if not encryption_key:
            raise RuntimeError("DATA_ENCRYPTION_KEY is required to read saved screening data.")
        from cryptography.fernet import Fernet, InvalidToken

        try:
            serialized = Fernet(encryption_key.encode("ascii")).decrypt(ciphertext.encode("ascii"))
        except (InvalidToken, ValueError, UnicodeEncodeError) as error:
            raise ValueError("Saved screening data could not be decrypted; verify the configured key.") from error
    try:
        decoded = json.loads(serialized)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Saved screening data has an invalid format.") from error
    if not isinstance(decoded, dict):
        raise ValueError("Saved screening data has an invalid format.")
    return decoded
