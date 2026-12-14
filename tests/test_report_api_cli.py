import csv
import json

from fastapi.testclient import TestClient

from recruitrag.api import app
from recruitrag.cli import main
from recruitrag.report import to_csv, to_html, to_json, to_markdown


def test_reports(result, tmp_path):
    p = to_csv(result, tmp_path / "r.csv")
    rows = list(csv.DictReader(p.open()))
    assert rows[0]["candidate"] == "aisha_rahman" and "email" not in rows[0]
    assert "email" in next(csv.DictReader(to_csv(result, tmp_path / "c.csv", include_contact=True).open()))
    assert json.loads(to_json(result, tmp_path / "r.json").read_text())["candidates"]
    assert "aisha_rahman" in to_markdown(result, top=1)
    html = to_html(result)
    assert "<script" not in html and "aisha_rahman" in html


def test_html_escapes_untrusted_text():
    from recruitrag.pipeline import screen

    res = screen("Role\nRequirements:\n- Python", {"<img src=x onerror=alert(1)>": "Python developer"}, backend="tfidf")
    assert "<img src=x" not in to_html(res)


def test_cli(tmp_path, capsys):
    main(["screen", "--jd", "data/job_description.txt", "--resumes", "data/resumes", "--offline", "--top", "2", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert "aisha_rahman" in out and (tmp_path / "report.html").exists()


def test_api(jd_text, resumes):
    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"
    files = [("resumes", (f"{k}.txt", v.encode(), "text/plain")) for k, v in resumes.items()]
    r = client.post("/screen", data={"job_description": jd_text, "offline": "true"}, files=files)
    assert r.status_code == 200
    body = r.json()
    assert body["ranking"][0]["candidate"] == "aisha_rahman"
    a = client.post("/chat", json={"session_id": body["session_id"], "question": "top 1"})
    assert "aisha_rahman" in a.json()["answer"]
    assert client.post("/chat", json={"session_id": "nope", "question": "x"}).status_code == 404
    bad = client.post("/screen", data={"job_description": jd_text}, files=[("resumes", ("x.exe", b"hi", "application/octet-stream"))])
    assert bad.status_code == 400
