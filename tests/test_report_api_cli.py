import csv
import json

from fastapi.testclient import TestClient

from recruitrag.api import create_app, current_principal
from recruitrag.auth import Principal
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
    health = client.get("/health")
    ready = client.get("/ready")
    assert health.json()["status"] == "ok"
    assert ready.json()["status"] == "ready"
    assert health.headers["x-request-id"]
    assert health.headers["x-content-type-options"] == "nosniff"
    requisition_response = client.post(
        "/requisitions",
        json={"title": "Senior AI Engineer", "department": "Engineering", "location": "London"},
    )
    assert requisition_response.status_code == 201
    requisition = requisition_response.json()
    assert requisition["status"] == "draft"
    assert client.get("/requisitions").json()[0]["requisition_id"] == requisition["requisition_id"]
    assert client.get(f"/requisitions/{requisition['requisition_id']}").json()["title"] == "Senior AI Engineer"
    assert client.post("/requisitions", json={"title": "  "}).status_code == 422
    submitted = client.post(f"/requisitions/{requisition['requisition_id']}/submit")
    assert submitted.status_code == 200 and submitted.json()["status"] == "pending"
    approval_id = submitted.json()["approval_id"]
    assert client.get(f"/requisitions/{requisition['requisition_id']}/approvals").json()[0]["approval_id"] == approval_id
    # With a second administrator available, nobody approves their own request.
    store.grant_membership(
        issuer="local",
        subject="independent-approver",
        email=None,
        tenant_id=store.organization_id,
        role="admin",
    )
    self_approval = client.post(
        f"/requisitions/{requisition['requisition_id']}/approvals/{approval_id}/decision",
        json={"decision": "approved"},
    )
    assert self_approval.status_code == 403
    assert store.get_requisition(requisition["requisition_id"], "local-development")["status"] == "pending_approval"

    api_app.dependency_overrides[current_principal] = lambda: Principal(
        "independent-approver", frozenset(), issuer="local"
    )
    missing_rejection_reason = client.post(
        f"/requisitions/{requisition['requisition_id']}/approvals/{approval_id}/decision",
        json={"decision": "rejected"},
    )
    assert missing_rejection_reason.status_code == 422
    approved = client.post(
        f"/requisitions/{requisition['requisition_id']}/approvals/{approval_id}/decision",
        json={"decision": "approved", "reason": "Budget and role scope approved."},
    )
    assert approved.status_code == 200
    assert approved.json()["requisition"]["status"] == "approved"
    assert client.post(
        f"/requisitions/{requisition['requisition_id']}/approvals/{approval_id}/decision",
        json={"decision": "rejected", "reason": "Too late."},
    ).status_code == 409
    api_app.dependency_overrides.clear()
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

    # A valid identity can select only tenants with an active membership, and
    # a viewer membership cannot see another tenant's screening run.
    store.create_tenant("other", "other-org", "Other Organization")
    store.grant_membership(
        issuer="local",
        subject="local-development",
        email=None,
        tenant_id="other",
        role="viewer",
    )
    other_tenant = {"X-Tenant-ID": "other"}
    assert client.get("/runs", headers=other_tenant).json() == []
    assert client.get(f"/runs/{body['session_id']}", headers=other_tenant).status_code == 404
    assert client.get("/requisitions", headers=other_tenant).json() == []
    assert client.get(f"/requisitions/{requisition['requisition_id']}", headers=other_tenant).status_code == 404
    assert client.get(f"/requisitions/{requisition['requisition_id']}/approvals", headers=other_tenant).status_code == 404
    denied_screen = client.post(
        "/screen",
        headers=other_tenant,
        data={"job_description": "Role\nRequirements:\n- Python"},
        files=[("resumes", ("resume.txt", b"Python", "text/plain"))],
    )
    assert denied_screen.status_code == 403
    assert client.post("/requisitions", headers=other_tenant, json={"title": "Forbidden role"}).status_code == 403
    assert client.get("/runs", headers={"X-Tenant-ID": "not-a-member"}).status_code == 403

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


def test_csv_export_neutralizes_spreadsheet_formulas(tmp_path):
    from recruitrag.pipeline import screen
    from recruitrag.report import to_csv

    result = screen("Engineer\nRequirements:\n- Python", {"=HYPERLINK(1)": "Python"}, backend="tfidf", blind=False)
    assert "'=HYPERLINK(1)" in to_csv(result, tmp_path / "out.csv").read_text(encoding="utf-8")


def test_unreadable_resumes_database_errors_and_request_ids():
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError

    from recruitrag.api import create_app
    from recruitrag.storage import RunStore

    store = RunStore("sqlite://", "default")
    store.create_schema()
    app = create_app(store)

    @app.get("/broken")
    def broken():
        raise OperationalError("SELECT private", {}, Exception("private"))

    try:
        with TestClient(app) as client:
            response = client.post("/screen", data={"job_description": "Engineer\nRequirements:\n- Python"},
                                   files=[("resumes", ("scan.txt", b"   \n"))])
            assert response.status_code == 422 and "scan.txt" in response.json()["detail"]
            failed = client.get("/broken", headers={"X-Request-ID": "bad id " + "x" * 300})
            assert failed.status_code == 503 and "private" not in failed.text
            assert len(failed.headers["X-Request-ID"]) == 32
            assert client.get("/health", headers={"X-Request-ID": "trace-1"}).headers["X-Request-ID"] == "trace-1"
    finally:
        store.engine.dispose()


def test_csv_safe_covers_hidden_and_full_width_formula_prefixes():
    from recruitrag.report import csv_safe

    for value in ("=1+1", " @x", "\ufeff=1", "\u200b-1", "\uff1d1+1"):
        assert csv_safe(value) == "'" + value
    assert csv_safe("Python") == "Python" and csv_safe(3) == 3
