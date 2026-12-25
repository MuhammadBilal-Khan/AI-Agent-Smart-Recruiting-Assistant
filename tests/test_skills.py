from datetime import date

import pytest

from recruitrag.privacy import redact
from recruitrag.skills import estimate_years, extract_mentions, extract_skills


def test_short_aliases_do_not_match_inside_words():
    # regression: "ts" used to match inside "agents"/"outputs"
    assert "typescript" not in extract_skills("Understanding of AI agents and LLM outputs")


def test_symbols_and_aliases():
    s = extract_skills("Wrote C++ and C# services, deployed with k8s and GitHub Actions")
    assert {"c++", "c#", "kubernetes", "ci/cd"} <= set(s)


def test_implied_vs_literal():
    assert "llm" in extract_skills("Built apps with the OpenAI API")
    assert "llm" not in extract_mentions("Built apps with the OpenAI API")


def test_years_merge_overlaps_and_skip_education():
    text = "Dev  Jan 2020 – Dec 2022\nLead  2022 – 2024\nB.S. Computer Science 2014 – 2018 University"
    assert estimate_years(text, today=date(2026, 6, 1)) == 4.0


def test_years_present_and_stated_fallback():
    assert estimate_years("Engineer 2024 – Present", today=date(2026, 6, 1)) == 2.5
    assert estimate_years("Over 7 years of experience in sales") == 7.0
    assert estimate_years("No dates here") == 0.0


def test_years_use_months_and_numeric_dates():
    today = date(2026, 6, 1)
    assert estimate_years("Dev, Nov 2022 - Jan 2023", today=today) == 0.2
    assert estimate_years("Dev 03/2020 - 02/2021", today=today) == 1.0


def test_years_skip_education_sections_and_future_dates():
    today = date(2026, 6, 1)
    text = "EDUCATION\nComputer Science\n2014 - 2018\nWORK EXPERIENCE\nDeveloper\n2020 - 2022"
    assert estimate_years(text, today=today) == 2.0
    assert estimate_years("Dev 2030 - 2035", today=today) == 0.0


@pytest.mark.parametrize("dates, years", [
    ("2020-01 - 2021-12", 2.0), ("2020/01 - 2021/12", 2.0), ("15 Jan 2020 - 14 Jan 2022", 2.1),
    ("Jan 15, 2020 - Jan 14, 2022", 2.1), ("15/01/2020 - 14/01/2022", 2.1), ("Jan '20 - Dec '21", 2.0),
    ("01/20 - 12/21", 2.0), ("(2020-22)", 2.0), ("2020\u22122022", 2.0), ("Jan 2020 -\nDec 2021", 2.0),
    ("since 2020", 6.5), ("2020 - till date", 6.5),
])
def test_common_date_formats_count_and_survive_redaction(dates, years):
    text = f"Developer {dates}"
    assert estimate_years(text, today=date(2026, 6, 1)) == years
    assert redact(text) == text


@pytest.mark.parametrize("text, years", [
    ("Education\nMIT\n2010 - 2014\nTechnical Experience\nDev 2015 - 2020", 5.0),
    ("Education\nMIT\n2010 - 2014\nCareer\nAcme 2015 - 2020", 5.0),
    ("Education Technology Lead\n2015 - 2020", 5.0),
    ("Academic Coordinator, City School\n2015 - 2020", 5.0),
    ("Scrum Master 2015 - 2020", 5.0),
    ("Senior Engineer, University of Oxford 2015 - 2020", 5.0),
    ("BSc Computer Science\nMIT\n2010 - 2014\nDev 2015 - 2020", 5.0),
    ("2010 - 2014\nBSc Computer Science", 0.0),
])
def test_education_is_separated_from_jobs(text, years):
    assert estimate_years(text, today=date(2026, 6, 1)) == years
