import pytest
from cryptography.fernet import Fernet

from recruitrag.pipeline import screen
from recruitrag.privacy import extract_contact, guess_name, protect_payload, redact, unprotect_payload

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


def test_full_payload_is_encrypted_and_rejects_wrong_key():
    key = Fernet.generate_key().decode("ascii")
    payload = {
        "redacted_documents": {"candidate_1234abcd": "Built APIs"},
        "identities": {"candidate_1234abcd": {"name": "Jane Doe", "email": "jane@example.com"}},
    }
    encrypted = protect_payload(payload, key)
    assert "Jane Doe" not in encrypted and "jane@example.com" not in encrypted
    assert unprotect_payload(encrypted, key) == payload
    with pytest.raises(ValueError, match="could not be decrypted"):
        unprotect_payload(encrypted, Fernet.generate_key().decode("ascii"))


def test_production_payloads_require_an_encryption_key(monkeypatch):
    monkeypatch.delenv("DATA_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("RECRUITRAG_ENV", "production")
    with pytest.raises(RuntimeError, match="DATA_ENCRYPTION_KEY"):
        protect_payload({"result": {}})
    with pytest.raises(RuntimeError, match="DATA_ENCRYPTION_KEY"):
        unprotect_payload("encrypted-data")


def test_unencrypted_payloads_are_limited_to_development(monkeypatch):
    monkeypatch.delenv("DATA_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("RECRUITRAG_ENV", "test")
    encrypted = protect_payload({"result": {"ranking": []}})
    assert encrypted.startswith("dev:")
    monkeypatch.setenv("RECRUITRAG_ENV", "production")
    with pytest.raises(ValueError, match="development records"):
        unprotect_payload(encrypted)


@pytest.mark.parametrize("text", [
    "CURRICULUM VITAE\nJane Doe\nBuilt APIs. Jane led a team.",
    "Jane Doe | jane@example.com\nPython Engineer",
    "JANE DOE, PhD\nJane built APIs",
    "Jane Doe, CSM\nJane built APIs",
    "Jane Doe, MD\nJane built APIs",
    "New York, NY\nJane Doe",
    "Name: Jane Doe\nJane built APIs",
    "jane@example.com\nSenior Engineer\nJane Doe",
])
def test_names_are_found_past_headings_and_contact_details(text):
    out = redact(text, guess_name(text))
    assert "jane" not in out.casefold() and "doe" not in out.casefold()
    if "Engineer" in text:
        assert "Engineer" in out


def test_date_ranges_are_not_redacted_as_phone_numbers():
    text = "Engineer 2019 - 2022\nDeveloper 03.2016 - 05.2018\nCall 0300 111 2233"
    assert redact(text) == "Engineer 2019 - 2022\nDeveloper 03.2016 - 05.2018\nCall [phone]"
    assert extract_contact(text)["phone"] == "0300 111 2233"


def test_ms_abbreviation_is_kept_but_honorific_is_redacted():
    assert redact("MS Computer Science, MS SQL. Ms. Khan") == "MS Computer Science, MS SQL. [they] Khan"


@pytest.mark.parametrize("text", [
    "Olivia Bennett, Software Engineer\nOlivia built APIs",
    "Olivia Bennett / Nurse\nOlivia built APIs",
    "Olivia Bennett Software Engineer\nOlivia built APIs",
    "Software Engineer\nLondon, UK\nOlivia Bennett",
    "Olivia Bennett London, UK\nOlivia built APIs",
    "SKILLS\nPython\nOlivia Bennett",
    "WORK EXPERIENCE\nAcme Corp\nOlivia Bennett",
    "Python | Django | AWS\nOlivia Bennett\nBuilt Python tools",
    "Registered Nurse\nOlivia Bennett",
    "Head of Sales\nOlivia Bennett",
    "Name | Olivia Bennett\nOlivia built APIs",
    "olivia bennett\nolivia built APIs",
])
def test_names_are_redacted_in_common_layouts_without_losing_other_text(text):
    name = guess_name(text)
    out = redact(text, name)
    assert name.casefold() == "olivia bennett"
    assert "olivia" not in out.casefold() and "bennett" not in out.casefold()
    for kept in ("Software Engineer", "Python", "Registered Nurse", "Head of Sales", "built APIs", "London, UK"):
        assert (kept in text) == (kept in out)


@pytest.mark.parametrize("text, leaks", [
    ("محمد أحمد\nمحمد engineer", ["محمد"]),
    ("नेहा शर्मा\nनेहा led a team", ["नेहा"]),
    ("王小明\n王小明先生", ["王小明"]),
    ("José García\nJose Garcia built APIs", ["Jose", "José", "Garc"]),
    ("Conor O'Connor\nO\u2019Connor led", ["Connor"]),
    ("Maria del Carmen Garcia Lopez de Mendoza\nMaria led", ["Maria", "Mendoza"]),
    ("Nguyễn Văn An\nNguyen led", ["Nguy"]),
])
def test_international_names_are_redacted_everywhere(text, leaks):
    out = redact(text, guess_name(text))
    assert not [leak for leak in leaks if leak in out]


def test_name_parts_do_not_wipe_skills_or_companies():
    assert redact("Grant Young\nErnst & Young", "Grant Young") == "[name]\nErnst & Young"
    assert redact("Ruby Rose\nRuby on Rails", "Ruby Rose") == "[name]\nRuby on Rails"


def test_low_confidence_names_are_reported():
    result = screen("Engineer\nRequirements:\n- Python", {"a": "built python services for 3 years"}, backend="tfidf")
    assert any(result.scores[0].candidate_id in note for note in result.notes)


def test_contact_email_prefers_the_applicant_over_a_referee():
    text = "Olivia Bennett\nReferee: boss@corp.com\nolivia.bennett@x.com"
    assert extract_contact(text)["email"] == "olivia.bennett@x.com"
