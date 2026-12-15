import csv
import json

from fastapi.testclient import TestClient

from recruitrag.api import create_app
from recruitrag.cli import main
from recruitrag.report import to_csv, to_html, to_json, to_markdown
from recruitrag.storage import RunStore


def test_reports(result, tmp_path):
    p = to_csv(result, tmp_path / "r.csv")
    rows = list(csv.DictReader(p.open()))
    top_candidate = result.scores[0].candidate_id
    assert rows[0]["candidate"] == top_candidate and "email" not in rows[0]
    assert "email" in next(csv.DictReader(to_csv(result, tmp_path / "c.csv", include_contact=True).open()))
    assert json.loads(to_json(result, tmp_path / "r.json").read_text())["candidates"]
    assert top_candidate in to_markdown(result, top=1)
    html = to_html(result)
    assert "<script" not in html and top_candidate in html


def test_html_escapes_untrusted_text():
    from recruitrag.pipeline import screen

    res = screen("Role\nRequirements:\n- Python", {"<img src=x onerror=alert(1)>": "Python developer"}, backend="tfidf")
    assert "<img src=x" not in to_html(res)


def test_cli(tmp_path, capsys):
    main(["screen", "--jd", "data/job_description.txt", "--resumes", "data/resumes", "--offline", "--top", "2", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert "candidate_" in out and "aisha_rahman" not in out and (tmp_path / "report.html").exists()


def test_api(jd_text, resumes, monkeypatch):
    from cryptography.fernet import Fernet

    from recruitrag.privacy import unprotect_payload

    monkeypatch.setenv("DATA_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    store = RunStore("sqlite:///:memory:")
    api_app = create_app(store)
    client = TestClient(api_app)
    assert client.get("/health").json()["status"] == "ok"
    files = [("resumes", (f"{k}.txt", v.encode(), "text/plain")) for k, v in resumes.items()]
    r = client.post("/screen", data={"job_description": jd_text, "offline": "true"}, files=files)
    assert r.status_code == 200
    body = r.json()
    candidate_id = body["ranking"][0]["candidate"]
    assert candidate_id.startswith("candidate_")
    response_text = json.dumps(body)
    assert "Aisha Rahman" not in response_text and "@example.com" not in response_text
    a = client.post("/chat", json={"session_id": body["session_id"], "question": "top 1"})
    assert candidate_id in a.json()["answer"]
    assert client.post("/chat", json={"session_id": "nope", "question": "x"}).status_code == 404
    assert client.get("/runs").json()[0]["run_id"] == body["session_id"]
    assert client.get(f"/runs/{body['session_id']}").json()["job_title"]
    stored = store.get_run(body["session_id"], "local-development")
    assert stored is not None
    assert "Aisha Rahman" not in stored["payload_encrypted"]
    assert "aisha@example.com" not in stored["payload_encrypted"]
    assert unprotect_payload(stored["payload_encrypted"])["identities"][candidate_id]["name"] == "Aisha Rahman"
    identities = client.get(f"/runs/{body['session_id']}/identities").json()
    assert identities["available"] and identities["identities"][candidate_id]["name"] == "Aisha Rahman"
    assert any(event["event_type"] == "identity.revealed" for event in client.get("/admin/audit").json())
    bad = client.post("/screen", data={"job_description": jd_text}, files=[("resumes", ("x.exe", b"hi", "application/octet-stream"))])
    assert bad.status_code == 400
