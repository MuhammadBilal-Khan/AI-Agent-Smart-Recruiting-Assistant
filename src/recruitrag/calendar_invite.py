"""Calendar invitations (iCalendar, RFC 5545) that Google, Outlook and Apple calendars accept."""

from __future__ import annotations

from datetime import datetime, timezone


def _text(value: str) -> str:
    value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return value.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def _stamp(value: datetime) -> str:
    value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _fold(line: str) -> str:
    """Lines longer than 75 bytes continue on the next line after a space."""
    parts, current = [], ""
    for character in line:
        if len((current + character).encode("utf-8")) > 74:
            parts.append(current)
            current = ""
        current += character
    return "\r\n ".join([*parts, current])


def interview_invite(*, uid: str, starts_at: datetime, ends_at: datetime, title: str, location: str,
                     organizer: str, attendee: str, cancelled: bool, sequence: int) -> tuple[str, str]:
    """Return the method and the file. A later sequence replaces an earlier invitation."""
    method = "CANCEL" if cancelled else "REQUEST"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//RecruitRAG//Interviews//EN", f"METHOD:{method}",
        "BEGIN:VEVENT", f"UID:{uid}@recruitrag", f"SEQUENCE:{sequence}", f"DTSTAMP:{_stamp(datetime.now(timezone.utc))}",
        f"DTSTART:{_stamp(starts_at)}", f"DTEND:{_stamp(ends_at)}", f"SUMMARY:{_text(title)}",
        *([f"LOCATION:{_text(location)}"] if location else []),
        f"ORGANIZER:mailto:{organizer}", f"ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{attendee}",
        f"STATUS:{'CANCELLED' if cancelled else 'CONFIRMED'}", "END:VEVENT", "END:VCALENDAR",
    ]
    return method, "\r\n".join(_fold(line) for line in lines) + "\r\n"
