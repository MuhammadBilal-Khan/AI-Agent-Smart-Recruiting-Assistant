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
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d \t\u00a0().-]{8,}\d)(?!\w)")
_YEAR = r"(?:(?:0?[1-9]|1[0-2])[./-])?(?:19|20)\d{2}"
# "2019 - 2022" has the shape of a phone number. Consuming date ranges first
# keeps employment history intact for the experience estimate.
_DATE_RANGE_OR_PHONE = re.compile(
    rf"(?P<dates>(?<!\w){_YEAR}[ \t\u00a0]*[-\u2013\u2014][ \t\u00a0]*{_YEAR}(?![\w]|[.-]\d))|(?P<phone>{PHONE.pattern})"
)
URL = re.compile(r"(?:https?://|www\.)\S+|(?:linkedin|github)\.com/\S+", re.I)
PRONOUNS = re.compile(r"\b(?:he|him|his|himself|she|her|hers|herself)\b", re.I)
# Case-sensitive so "MS" (Microsoft, or a master's degree) is not taken for "Ms".
HONORIFICS = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|MR|MRS|MISS)\b\.?")
_NAME_LABEL = re.compile(r"^(?:full\s+)?name\s*[:\-]\s*", re.I)
_CREDENTIALS = re.compile(r",?\s*\b(?:ph\.?\s?d|mba|msc|bsc|cpa|pmp|cissp|cfa)\b\.?", re.I)
# Leading lines that look like a short name but are document or section titles.
_NOT_A_NAME = re.compile(
    r"^(?:curriculum\s+vitae|c\.?v\.?|r[e\u00e9]sum[e\u00e9]|(?:personal|contact)\s+(?:details|information)|contact|"
    r"(?:professional\s+|career\s+|executive\s+)?(?:profile|summary|objective)|about(?:\s+me)?|confidential|page)\W*$"
    r"|\b(?:engineer|developer|manager|analyst|consultant|designer|architect|scientist|specialist|"
    r"administrator|director|intern|assistant|officer|coordinator|accountant|technician)\b",
    re.I,
)
_NAME_PARTICLES = {"al", "bin", "bint", "da", "de", "del", "den", "der", "di", "dos", "el", "ibn", "la", "le", "van", "von"}
# Fields that tend to carry protected attributes and are irrelevant to skills.
SENSITIVE_LINE = re.compile(
    r"^\s*(date of birth|dob|age|gender|sex|marital status|religion|nationality|father'?s name)\b.*$",
    re.I | re.M,
)


def identity_key_hash(email: str) -> str:
    normalized_email = email.strip().casefold()
    if not normalized_email:
        raise ValueError("An email address is required to resolve candidate duplicates.")
    return _keyed_hash(b"recruitrag:candidate-email-lookup:v1", normalized_email)


def client_address_hash(address: str) -> str:
    """A keyed hash, so rate-limit counters never store an applicant's IP address."""
    return _keyed_hash(b"recruitrag:client-address:v1", address)


def _keyed_hash(purpose: bytes, value: str) -> str:
    encryption_key = os.getenv("DATA_ENCRYPTION_KEY")
    if not encryption_key:
        if os.getenv("RECRUITRAG_ENV", "development").lower() not in {"development", "test"}:
            raise RuntimeError("DATA_ENCRYPTION_KEY is required outside development.")
        encryption_key = "recruitrag-development-only"
    lookup_key = hmac.new(
        encryption_key.encode("utf-8"),
        purpose,
        hashlib.sha256,
    ).digest()
    return hmac.new(lookup_key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def extract_contact(text: str) -> dict[str, str]:
    contact: dict[str, str] = {}
    name = guess_name(text)
    if name:
        contact["name"] = name
    m = EMAIL.search(text)
    if m:
        contact["email"] = m.group(0)
    phone = next((m.group("phone") for m in _DATE_RANGE_OR_PHONE.finditer(text) if m.group("phone")), None)
    if phone:
        contact["phone"] = phone.strip()
    links = URL.findall(text)
    if links:
        contact["links"] = ", ".join(dict.fromkeys(l.rstrip(".,);") for l in links))
    return contact


def guess_name(text: str) -> str:
    """Best guess at the applicant's name from the opening lines.

    Titles ("Curriculum Vitae"), job titles and contact details are skipped, and
    a name sharing its line with contact details ("Jane Doe | jane@x.com") is found.
    """
    lines = [line.strip().lstrip("#").strip() for line in text.splitlines()]
    for line in [line for line in lines if line][:6]:
        line = _NAME_LABEL.sub("", line)
        has_contact = bool(EMAIL.search(line) or URL.search(line) or any(ch.isdigit() for ch in line))
        skipped = has_contact
        for segment in re.split(r"\s*[|\u00b7\u2022\t]\s*|\s+[\u2013\u2014-]\s+", line):
            segment = _CREDENTIALS.sub("", segment).strip(" ,;*_")
            if not segment:
                continue
            if EMAIL.search(segment) or URL.search(segment) or any(ch.isdigit() for ch in segment):
                continue
            if _NOT_A_NAME.search(segment):
                skipped = True
                continue
            if 1 <= len(segment.split()) <= 5:
                return segment
        if not skipped:
            break
    return ""


def _redact_name(text: str, name: str) -> str:
    text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "[name]", text, flags=re.I)
    parts = {part.strip(".'\u2019-") for part in re.findall(r"[^\W\d_][\w.'\u2019-]*", name)}
    for part in sorted(parts, key=len, reverse=True):
        if len(part) < 2 or part.casefold() in _NAME_PARTICLES:
            continue
        # Lower case is left alone so a name like "Will" does not wipe the word "will".
        variants = "|".join(re.escape(v) for v in sorted({part, part.title(), part.upper()} - {part.lower()}))
        if variants:
            text = re.sub(rf"(?<!\w)(?:{variants})(?!\w)", "[name]", text)
    return text


def redact(text: str, name: str = "") -> str:
    out = SENSITIVE_LINE.sub("", text)
    out = EMAIL.sub("[email]", out)
    out = URL.sub("[link]", out)
    out = _DATE_RANGE_OR_PHONE.sub(lambda m: m.group("dates") or "[phone]", out)
    if name:
        out = _redact_name(out, name)
    out = HONORIFICS.sub("[they]", PRONOUNS.sub("[they]", out))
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
