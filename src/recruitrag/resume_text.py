"""Date ranges and job-title words shared by redaction and experience estimates."""

from __future__ import annotations

import re

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
DASH = "[-\u2010-\u2015\u2212]"
_SPACE = r"[^\S\n]"
_YEAR = r"(?:19|20)\d{2}"
_MONTH_NUMBER = r"(?:0?[1-9]|1[0-2])"
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
_MONTH_NAME = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
# Longest forms first, so "2020-01-15" is not read as the year 2020 alone.
DATE = (
    rf"(?:(?:{_DAY}(?:st|nd|rd|th)?{_SPACE}+)?{_MONTH_NAME}\.?(?:{_SPACE}+{_DAY}(?:st|nd|rd|th)?(?!\d))?,?"
    rf"(?:{_SPACE}+|-)?(?:{_YEAR}|['\u2018\u2019]\d{{2}})"
    rf"|{_YEAR}[-/.](?:0[1-9]|1[0-2])(?:[-/.]{_DAY})?(?!\d)"
    rf"|{_DAY}[-/.]{_DAY}[-/.]{_YEAR}"
    rf"|{_MONTH_NUMBER}[-/.]{_YEAR}"
    rf"|(?:0[1-9]|1[0-2])/\d{{2}}(?![\d/])"
    rf"|{_YEAR})"
)
_PRESENT = r"(?:(?:till|until|to)\s+)?(?:present|current(?:ly)?|now|ongoing|today|date)\b"
DATE_RANGE = re.compile(
    rf"(?<![\w/.])(?P<start>{DATE}){_SPACE}*(?:{DASH}|\b(?:to|until|till|through|thru)\b){_SPACE}*"
    rf"(?:(?P<end>{DATE})(?![\w]|[-/.]\d)|(?P<present>{_PRESENT})"
    # "2020-22"; "2020-11" is November 2020, so the end must be above 12.
    rf"|(?P<short_end>(?:1[3-9]|[2-9]\d))(?![\w]|[-/. ]?\d))",
    re.I,
)
SINCE = re.compile(rf"\bsince\s+(?P<start>{DATE})(?!\w)", re.I)

ROLE = re.compile(
    r"\b(?:engineer|developer|dev|programmer|manager|analyst|consultant|designer|architect|scientist|specialist|"
    r"administrator|director|intern|trainee|assistant|associate|officer|coordinator|accountant|technician|nurse|"
    r"teacher|lecturer|professor|researcher|tutor|lead|head|chief|president|founder|owner|supervisor|"
    r"representative|executive|advisor|adviser|recruiter|writer|editor|tester|scrum\s+master|doctor|physician|"
    r"pharmacist|therapist|lawyer|attorney|paralegal|electrician|mechanic|driver|chef|cashier|clerk|secretary|"
    r"receptionist|buyer|planner|strategist|marketer|freelancer|contractor|operator|ceo|cto|cfo|coo|vp)s?\b",
    re.I,
)


def parse_date(token: str) -> tuple[int, int | None]:
    """(year, month or None). Ambiguous numeric dates are read day first."""
    token = token.lower()
    if match := re.search(_MONTH_NAME, token):
        year = re.search(rf"{_YEAR}|['\u2018\u2019]\d{{2}}", token[match.end():]).group(0)
        return _full_year(year), MONTHS.index(match.group(0)[:3]) + 1
    numbers = [int(part) for part in re.split(r"[-/.]", token)]
    if numbers[0] > 999:
        return numbers[0], numbers[1] if len(numbers) > 1 else None
    if len(numbers) == 3:
        day, month, year = numbers
        return year, month if month <= 12 else day if day <= 12 else None
    return _full_year(str(numbers[1])), numbers[0]


def _full_year(value: str) -> int:
    year = int(value.strip("'\u2018\u2019"))
    return year if year > 99 else year + (2000 if year < 70 else 1900)
