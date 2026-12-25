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
import unicodedata
from typing import Any

from .resume_text import DATE_RANGE, ROLE
from .skills import remove_skills

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d \t\u00a0().-]{8,}\d)(?!\w)")
# "2019 - 2022" has the shape of a phone number. Consuming date ranges first
# keeps employment history intact for the experience estimate.
_DATE_RANGE_OR_PHONE = re.compile(rf"(?P<dates>{DATE_RANGE.pattern})|(?P<phone>{PHONE.pattern})", re.I)
URL = re.compile(r"(?:https?://|www\.)\S+|(?:linkedin|github)\.com/\S+", re.I)
PRONOUNS = re.compile(r"\b(?:he|him|his|himself|she|her|hers|herself)\b", re.I)
# Case-sensitive so "MS" (Microsoft, or a master's degree) is not taken for "Ms".
HONORIFICS = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|MR|MRS|MISS)\b\.?")
_NAME_LABEL = re.compile(r"^(?:(?:full|candidate|applicant)(?:'s)?\s+name|name|applicant|candidate)\s*(?:[:|\t\u2013-]\s*|$)", re.I)
_CREDENTIALS = re.compile(r",?\s*\b(?:ph\.?\s?d|mba|m\.?sc|b\.?sc|cpa|pmp|cissp|cfa|rn|md|esq|jr|sr)\b\.?(?=\W|$)", re.I)
_TITLE_START = re.compile(
    r"\b(?:senior|junior|principal|staff|lead|registered|certified|chartered|software|data|machine|web|frontend|"
    r"front-end|backend|back-end|full[- ]?stack|devops|cloud|mobile|product|project|program|marketing|sales|financial|"
    r"business|operations|human|graphic|mechanical|electrical|civil|systems?|network|security|research|graduate|"
    r"qa|ux|ui|it|hr|ai|ml)\b", re.I,
)
# Words found in headings, organisations and phrases, but not in names.
_NOT_NAME_WORDS = frozenset("""
curriculum vitae cv resume personal contact details information profile summary objective about confidential page
education academic qualifications experience employment history skills projects certifications awards languages
references interests hobbies publications technical professional career work key core competencies achievements
email phone mobile address linkedin github website portfolio nationality gender
inc ltd llc corp corporation company gmbh plc group solutions technologies services systems university college
school institute academy bank hospital street road avenue lane city state remote
and or of for with from the using
management learning development engineering science analysis design marketing accounting finance communication
""".split())
_PLACE = re.compile(
    r",\s*(?:(?-i:UK|USA?|UAE|A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|"
    r"S[CD]|T[NX]|UT|V[AT]|W[AIVY])|united\s+(?:states|kingdom|arab\s+emirates)|england|scotland|wales|ireland|india|pakistan|"
    r"bangladesh|canada|australia|germany|france|spain|italy|netherlands|nigeria|kenya|egypt|saudi\s+arabia|"
    r"singapore|philippines|china|japan|brazil|mexico|california|texas)\.?$", re.I,
)
_NAME_PARTICLES = {"al", "bin", "bint", "da", "de", "del", "den", "der", "di", "do", "dos", "el", "ibn", "la", "las",
                   "le", "los", "van", "von", "y"}
# In a resume typed in lower case these are more likely ordinary words than names.
_COMMON_WORDS = {"will", "grant", "mark", "may", "bill", "art", "hope", "faith", "grace", "joy", "chase", "drew",
                 "young", "long", "small", "short", "best", "price", "page", "rich", "pat", "sue", "rob", "brown",
                 "green", "white", "black", "king", "cook", "baker", "bond", "case", "field", "rose", "stone", "major"}
# Scripts written without spaces between words, where a name can touch its neighbours.
_UNSPACED = re.compile("[\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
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
    emails = [m.group(0) for m in EMAIL.finditer(text)]
    if emails:
        # A referee's address can come first; prefer the one that matches the name.
        contact["email"] = next((e for e in emails if name and _matches_email(name, [e])), emails[0])
    phone = next((m.group("phone") for m in _DATE_RANGE_OR_PHONE.finditer(text) if m.group("phone")), None)
    if phone:
        contact["phone"] = phone.strip()
    links = URL.findall(text)
    if links:
        contact["links"] = ", ".join(dict.fromkeys(l.rstrip(".,);") for l in links))
    return contact


def _fold(text: str) -> str:
    """Lower case without accents, for comparisons."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)).casefold()


def _matches_email(name: str, emails: list[str]) -> bool:
    mailboxes = [_fold(email.split("@")[0]) for email in emails]
    parts = [re.sub(r"\W", "", _fold(part)) for part in name.split()]
    return any(part in mailbox for part in parts if len(part) >= 3 for mailbox in mailboxes)


def _name_part(segment: str) -> str:
    """The segment without credentials or a job title, or "" when it cannot be a name."""
    segment = _CREDENTIALS.sub("", segment).strip(" ,;:*_()")
    title = min((m.start() for m in (ROLE.search(segment), _TITLE_START.search(segment)) if m), default=None)
    if title is not None:
        segment = segment[:title].strip(" ,;:*_()-")
        if len(segment.split()) < 2:
            return ""
    words = segment.split()
    if not 1 <= len(words) <= 7 or any(ch.isdigit() or ch in "@/+#&" for ch in segment):
        return ""
    if any(re.sub(r"\W", "", word.casefold()) in _NOT_NAME_WORDS for word in words):
        return ""
    if segment.endswith((".", "!", "?")) and len(words[-1]) > 3:
        return ""  # a sentence
    if not remove_skills(segment).strip(" ,;"):
        return ""
    if segment != segment.lower() and any(
        word[0].islower() and word.casefold().strip(".") not in _NAME_PARTICLES for word in words
    ):
        return ""  # "Olivia built"
    return segment


def find_name(text: str) -> tuple[str, bool]:
    """The applicant's likely name, and whether that guess can be relied on.

    Every opening line is scored, rather than taking the first plausible one,
    because titles, places and headings often come before the name.
    """
    lines = [line.strip().lstrip("#").strip() for line in text.splitlines()]
    lines = [line for line in lines if line][:15]
    emails = EMAIL.findall(text)
    best, best_score = "", 0.0
    for position, line in enumerate(lines):
        label = _NAME_LABEL.match(line)
        if label:
            value = line[label.end():] or (lines[position + 1] if position + 1 < len(lines) else "")
            value = re.split(r"\s*[|\u00b7\u2022\t]\s*", value)[0]
            if name := _name_part(value):
                return name, True
            continue
        line = _CREDENTIALS.sub("", line)
        place = _PLACE.search(line)
        if place:
            # "London, UK" is skipped and "Olivia Bennett London, UK" still holds a name.
            # Two words could be "New York, NY" or "Jane Doe, MD", so those only score less.
            words = line[:place.start()].split()
            if len(words) < 2:
                continue
            line = " ".join(words[:-1] if len(words) > 2 else words)
        for segment in re.split(r"\s*[|\u00b7\u2022\t]\s*|\s+[\u2010-\u2015/-]\s+", line):
            parts = [part.strip() for part in segment.split(",")]
            # "Bennett, Olivia" is one name; "Olivia Bennett, Engineer" is a name and a title.
            options = [segment] if len(parts) == 2 and all(len(part.split()) == 1 for part in parts) else parts[:1]
            for option in options:
                name = _name_part(option)
                if not name:
                    continue
                count = len(name.split())
                cased = name.lower() != name.upper()
                agrees = _matches_email(name, emails)
                if not agrees and ((count == 1 and position and cased) or (cased and name.islower() and position > 1)):
                    continue
                score = 5.0 if 2 <= count <= 4 else 4.0 if count > 4 else 2.0
                score += 5.0 * agrees - 0.3 * position - 2.0 * ("," in option) - 3.0 * bool(place) - (remove_skills(name) != name)
                if score > best_score:
                    best, best_score = name, score
    return best, best_score >= 4.0


def guess_name(text: str) -> str:
    return find_name(text)[0]


def same_person_name(first: str, second: str) -> bool:
    """Whether two names could be one person's: equal, or one adds middle names to the other."""
    a, b = ({re.sub(r"\W", "", part) for part in _fold(name).split()} - {""} for name in (first, second))
    return bool(a) and (a == b or (min(len(a), len(b)) >= 2 and (a <= b or b <= a)))


def comparable_email(email: str | None) -> str:
    """Lower case, without the "+tag" that still delivers to the same mailbox."""
    mailbox, at, domain = (email or "").strip().casefold().partition("@")
    return f"{mailbox.split('+')[0]}@{domain}" if at else ""


def _name_pattern(part: str) -> str:
    """Match a name with or without its accents, and with any style of apostrophe or hyphen."""
    pattern = ""
    for ch in unicodedata.normalize("NFD", part):
        if "\u0300" <= ch <= "\u036f":
            continue
        if ch in "'\u2018\u2019\u02bc`":
            pattern += "['\u2018\u2019\u02bc`]?"
        elif ch in "-\u2010\u2011":
            pattern += "[-\u2010\u2011 ]?"
        elif ch.isspace():
            pattern += r"\s+"
        else:
            pattern += re.escape(ch) + ("[\u0300-\u036f]*" if ch.isalpha() else "")
    return pattern if _UNSPACED.search(part) else rf"(?<!\w){pattern}(?!\w)"


def _redact_name(text: str, name: str) -> str:
    # Decomposed text lets one pattern match both accented and plain spellings.
    text = unicodedata.normalize("NFD", text)
    text = re.sub(_name_pattern(name), "[name]", text, flags=re.I)
    lower_case_name = name == name.lower()
    for part in sorted({part.strip(".,;:'\u2019()-") for part in name.split()}, key=len, reverse=True):
        if len(part) < 2 or part.casefold() in _NAME_PARTICLES or not remove_skills(part).strip():
            continue
        cased = part.lower() != part.upper()
        variants = {part, part.title(), part.upper()}
        # Lower case is left alone so a name like "Will" does not wipe the word "will".
        if cased and (not lower_case_name or part in _COMMON_WORDS):
            variants.discard(part.lower())
        pattern = "|".join(_name_pattern(variant) for variant in sorted(variants))
        # "Ernst & Young" and "Ruby on Rails" are not the applicant.
        text = re.sub(rf"(?<!& )(?:{pattern})(?! on Rails)", "[name]", text)
    return unicodedata.normalize("NFC", text)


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
