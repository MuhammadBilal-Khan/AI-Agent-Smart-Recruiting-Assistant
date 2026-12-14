from recruitrag.privacy import extract_contact, guess_name, redact

RESUME = """Aisha Rahman
aisha@example.com · +92 300 1112233
github.com/aisha-demo
Gender: Female
She built a RAG pipeline in Python.
"""


def test_contact_extracted_before_redaction():
    c = extract_contact(RESUME)
    assert c["email"] == "aisha@example.com"
    assert "300" in c["phone"]
    assert "github.com/aisha-demo" in c["links"]


def test_redaction_removes_identity_signals():
    out = redact(RESUME, guess_name(RESUME))
    for leaked in ("Aisha", "Rahman", "aisha@example.com", "1112233", "github.com", "Female", "She "):
        assert leaked not in out
    assert "RAG pipeline in Python" in out


def test_name_redaction_is_case_sensitive():
    out = redact("Will Grant\nI will build things.", "Will Grant")
    assert "I will build things" in out
