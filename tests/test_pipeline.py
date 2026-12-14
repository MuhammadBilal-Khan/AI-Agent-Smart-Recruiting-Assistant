import pytest

from recruitrag.pipeline import screen


def test_ranking_order(result):
    ids = [s.candidate_id for s in result.scores]
    assert ids[0] == "aisha_rahman"
    assert ids[-1] == "imran_yousaf"
    assert result.get("aisha_rahman").tier == "Strong"
    assert result.get("hamza_tariq").tier == "Weak"
    totals = [s.total for s in result.scores]
    assert totals == sorted(totals, reverse=True)


def test_explanations_have_evidence_and_gaps(result):
    a = result.get("aisha_rahman")
    assert a.strengths and all("evidence" in s for s in a.strengths)
    z = result.get("zainab_ali")
    assert {"ai agents", "tool calling"} <= set(z.missing_must_skills)
    assert any("tool calling" in g for g in z.gaps)


def test_alternatives_do_not_penalise(result):
    # "OpenAI API or Claude": having only one of them satisfies the requirement
    m = result.get("mariam_khan")
    llm_req = next(x for x in m.matches if "such as the OpenAI API" in x.requirement)
    assert llm_req.skills_missing == []


def test_scoring_is_blind(jd_text, resumes):
    """Swapping name, email, phone, links and gender must leave the scored text and score unchanged."""
    original = resumes["aisha_rahman"]
    swapped = (
        original.replace("Aisha Rahman", "Mohammed Okafor")
        .replace("aisha.rahman@example.com", "x@y.org")
        .replace("+92 300 1112233", "+44 7700 900123")
        .replace("github.com/aisha-demo", "github.com/someone-else")
        .replace("Female", "Male")
        .replace("She builds", "He builds")
    )
    assert swapped != original
    a = screen(jd_text, {**resumes, "aisha_rahman": original}, backend="tfidf")
    b = screen(jd_text, {**resumes, "aisha_rahman": swapped}, backend="tfidf")
    assert a.candidates["aisha_rahman"].text == b.candidates["aisha_rahman"].text
    assert a.get("aisha_rahman").total == b.get("aisha_rahman").total
    # and with blind screening off, the identity details do reach the scorer
    c = screen(jd_text, {**resumes, "aisha_rahman": original}, backend="tfidf", blind=False)
    d = screen(jd_text, {**resumes, "aisha_rahman": swapped}, backend="tfidf", blind=False)
    assert c.candidates["aisha_rahman"].text != d.candidates["aisha_rahman"].text


def test_redacted_text_has_no_pii(result):
    c = result.candidates["aisha_rahman"]
    assert "aisha.rahman@example.com" not in c.text and "Aisha" not in c.text
    assert c.contact["email"] == "aisha.rahman@example.com"  # kept for the recruiter only


def test_errors():
    with pytest.raises(ValueError):
        screen("Role\nRequirements:\n- Python", {})
    with pytest.raises(ValueError):
        screen("Nothing useful here", {"a": "Python dev"})
