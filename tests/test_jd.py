from recruitrag.jd import parse_jd


def test_sections_and_kinds(jd_text):
    title, reqs, _ = parse_jd(jd_text)
    assert "Agents & RAG" in title
    kinds = {r.kind for r in reqs}
    assert kinds == {"must", "nice"}
    assert all("responsib" not in r.text.lower() for r in reqs)
    must = [r for r in reqs if r.kind == "must"]
    assert len(must) == 6 and any("rag" in r.skills for r in must)


def test_min_years_detected():
    _, reqs, years = parse_jd("Backend Engineer\nRequirements:\n- 3+ years of Python\n- Docker")
    assert years == 3.0 and len(reqs) == 2


def test_unstructured_jd_falls_back_to_sentences():
    _, reqs, _ = parse_jd("We need someone who knows Python and Docker. Great team.")
    assert reqs and set(reqs[0].skills) == {"python", "docker"}
