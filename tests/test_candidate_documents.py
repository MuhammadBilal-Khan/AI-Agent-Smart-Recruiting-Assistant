"""Functional checks for candidate document history and search."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from fastapi.testclient import TestClient

from recruitrag.api import create_app
from recruitrag.privacy import protect_payload, unprotect_payload
from recruitrag.storage import (
    CandidateCommunication, CandidateDocument, CandidateRecord, DocumentSkill, Interview, InterviewFeedback,
    Offer, RecruitingTask, Requisition, RunStore, ScreeningRun, TenantMembership,
)


def test_candidate_document_lifecycle():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        requisition_id, candidate_id = uuid4().hex, uuid4().hex
        with store._sessions.begin() as session:
            member_id = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "local"))
            session.add(Requisition(requisition_id=requisition_id, tenant_id="local", title="Engineer",
                                    status="approved", created_by=member_id, created_at=now, updated_at=now))
        store.create_application(requisition_id=requisition_id, candidate_id=candidate_id,
                                 application_id=uuid4().hex, identity_encrypted=protect_payload({"name": "Example"}),
                                 source=None, actor_sub="local-development")
        first = store.add_candidate_document(candidate_id,
            protect_payload({"filename": "resume.txt", "text": "Python and SQL experience"}),
            protect_payload({"data": "cmVzdW1l"}), "local-development")
        second = store.add_candidate_document(candidate_id,
            protect_payload({"filename": "updated.txt", "text": "Python and cloud experience"}),
            protect_payload({"data": "dXBkYXRlZA=="}), "local-development")
        history = store.candidate_documents(candidate_id, 50, 0)
        assert {item["document_id"] for item in history} == {first["document_id"], second["document_id"]}
        matches = store.search_candidate_documents(candidate_id, "SQL", 20)
        assert len(matches) == 1 and matches[0]["filename"] == "resume.txt"
        assert not store.search_candidate_documents(candidate_id, "Java", 20)
        original = store.document_original(first["document_id"], "local-development")
        assert unprotect_payload(original)["data"] == "cmVzdW1l"
    finally:
        store.engine.dispose()


def test_candidate_document_api():
    store = RunStore("sqlite://", "default")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        requisition_id, candidate_id = uuid4().hex, uuid4().hex
        with store._sessions.begin() as session:
            member_id = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "default"))
            session.add(Requisition(requisition_id=requisition_id, tenant_id="default", title="Engineer",
                                    status="approved", created_by=member_id, created_at=now, updated_at=now))
        store.create_application(requisition_id=requisition_id, candidate_id=candidate_id,
                                 application_id=uuid4().hex, identity_encrypted=protect_payload({"name": "Example"}),
                                 source=None, actor_sub="local-development")
        with TestClient(create_app(store)) as client:
            path = f"/candidates/{candidate_id}/documents"
            upload = client.post(path, files={"document": ("resume.txt", b"Python and SQL experience", "text/plain")})
            assert upload.status_code == 201, upload.text
            document_id = upload.json()["document_id"]
            history = client.get(path)
            assert history.status_code == 200 and history.json()[0]["document_id"] == document_id
            search = client.get(f"{path}/search", params={"q": "SQL"})
            assert search.status_code == 200 and search.json()[0]["document_id"] == document_id
            indexed = client.get("/documents/by-skill", params={"skill": "Python"})
            assert indexed.status_code == 200 and indexed.json()[0]["document_id"] == document_id
            download = client.get(f"/documents/{document_id}/download")
            assert download.status_code == 200 and download.content == b"Python and SQL experience"
    finally:
        store.engine.dispose()


def test_structured_document_extraction_review():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        requisition_id, candidate_id = uuid4().hex, uuid4().hex
        with store._sessions.begin() as session:
            member_id = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "local"))
            session.add(Requisition(requisition_id=requisition_id, tenant_id="local", title="Engineer",
                                    status="approved", created_by=member_id, created_at=now, updated_at=now))
        store.create_application(requisition_id=requisition_id, candidate_id=candidate_id,
                                 application_id=uuid4().hex, identity_encrypted=protect_payload({"name": "Example"}),
                                 source=None, actor_sub="local-development")

        from recruitrag.document_processing import extract_document
        text = "Example Candidate\nPython developer with 6 years experience\nBSc Computer Science at Example University"
        structured = extract_document(text)
        assert "python" in structured["skills"]
        assert structured["years_experience"] == 6
        assert structured["fairness"]["protected_attributes_used"] is False
        assert any(item["line"] == 2 for item in structured["skills_evidence"])

        with TestClient(create_app(store)) as client:
            upload = client.post(
                f"/candidates/{candidate_id}/documents",
                files={"document": ("resume.txt", text.encode("utf-8"), "text/plain")},
            )
            assert upload.status_code == 201, upload.text
            document_id = upload.json()["document_id"]
            extraction = client.get(f"/documents/{document_id}/extraction")
            assert extraction.status_code == 200
            assert extraction.json()["structured"]["review_status"] == "needs_review"

            review = client.post(
                f"/documents/{document_id}/extraction/review",
                json={
                    "skills": ["python", "sql"],
                    "years_experience": 6.5,
                    "education": [{"line": 3, "excerpt": "BSc Computer Science"}],
                    "experience": [{"line": 2, "excerpt": "Python developer"}],
                    "note": "Confirmed against the original.",
                },
            )
            assert review.status_code == 200, review.text
            assert review.json()["structured"]["review_status"] == "reviewed"
            assert review.json()["structured"]["review"]["note"] == "Confirmed against the original."

            extracted_again = client.get(f"/documents/{document_id}/extraction")
            assert extracted_again.json()["structured"]["skills"] == ["python", "sql"]
    finally:
        store.engine.dispose()


def test_candidate_export_and_deletion():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        requisition_id, candidate_id = uuid4().hex, uuid4().hex
        with store._sessions.begin() as session:
            member_id = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "local"))
            session.add(Requisition(requisition_id=requisition_id, tenant_id="local", title="Engineer",
                                    status="approved", created_by=member_id, created_at=now, updated_at=now))
        store.create_application(
            requisition_id=requisition_id,
            candidate_id=candidate_id,
            application_id=uuid4().hex,
            identity_encrypted=protect_payload({"name": "Export Example", "email": "export@example.com"}),
            source=None,
            actor_sub="local-development",
        )
        store.add_candidate_document(
            candidate_id,
            protect_payload({"filename": "resume.txt", "text": "Python and SQL"}),
            protect_payload({"data": "cmVzdW1l"}),
            "local-development",
        )

        with TestClient(create_app(store)) as client:
            exported = client.get(f"/candidates/{candidate_id}/export")
            assert exported.status_code == 200, exported.text
            assert exported.json()["identity"]["email"] == "export@example.com"
            assert exported.json()["documents"][0]["text"]["filename"] == "resume.txt"

            deleted = client.delete(f"/candidates/{candidate_id}")
            assert deleted.status_code == 204
            assert client.get(f"/candidates/{candidate_id}").status_code == 404
            assert client.get(f"/candidates/{candidate_id}/documents").json() == []
    finally:
        store.engine.dispose()


def test_erasure_covers_every_record_and_export_is_complete():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        requisition_id = uuid4().hex
        with store._sessions.begin() as session:
            member_id = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "local"))
            session.add(Requisition(requisition_id=requisition_id, tenant_id="local", title="Engineer",
                                    status="approved", created_by=member_id, created_at=now, updated_at=now))
        with TestClient(create_app(store)) as client:
            imported = {"provider": "ats", "external_id": "77", "requisition_id": requisition_id,
                        "name": "Erase Me", "email": "erase@example.com"}
            application = client.post("/integrations/applications", json=imported).json()
            path, candidate_id = f"/applications/{application['application_id']}", application["candidate_id"]
            interview = client.post(f"{path}/interviews", json={
                "interviewer": "Sam", "starts_at": "2030-01-01T10:00:00Z", "ends_at": "2030-01-01T11:00:00Z",
                "criteria": ["Skill"]}).json()
            client.post(f"/interviews/{interview['interview_id']}/feedback",
                        json={"ratings": {"Skill": 4}, "notes": "Secret feedback"})
            client.post(f"{path}/offers", json={"terms": "Secret terms"})
            client.post(f"{path}/tasks", json={"title": "Call Erase Me", "due_at": "2030-01-01T10:00:00Z"})
            client.post(f"{path}/communications", json={"channel": "email", "subject": "Hi", "body": "Secret body"})
            client.post(f"/candidates/{candidate_id}/documents", files={"document": ("cv.txt", b"Python and SQL")})
            run = client.post("/screen", data={"job_description": "Engineer\nRequirements:\n- Python"}, files=[
                ("resumes", ("a.txt", b"Erase Me\nERASE@example.com\nBuilt Python services")),
                ("resumes", ("b.txt", b"Keep Me\nkeep@example.com\nBuilt Python services")),
            ]).json()

            exported = client.get(f"/candidates/{candidate_id}/export").json()
            assert exported["interviews"][0]["feedback"]["notes"] == "Secret feedback"
            assert exported["offers"][0]["terms"] == "Secret terms"
            assert exported["communications"][0]["body"] == "Secret body"
            assert exported["tasks"][0]["title"] == "Call Erase Me"
            assert exported["external_references"][0]["external_id"] == "77"
            assert [item["run_id"] for item in exported["screening_runs"]] == [run["session_id"]]

            assert client.delete(f"/candidates/{candidate_id}").status_code == 204
            with store._sessions() as session:
                for model in (Interview, InterviewFeedback, CandidateCommunication, Offer, RecruitingTask,
                              CandidateDocument, DocumentSkill):
                    assert session.scalars(select(model)).all() == [], model.__name__
            identities = client.get(f"/runs/{run['session_id']}/identities").json()["identities"]
            assert [contact["email"] for contact in identities.values()] == ["keep@example.com"]
            remaining = client.get(f"/runs/{run['session_id']}").json()
            assert [row["rank"] for row in remaining["ranking"]] == [1]
            assert set(remaining["details"]) == set(identities)

            # Nothing new can be attached, and a connector cannot bring the person back.
            assert client.post(f"{path}/communications",
                               json={"channel": "email", "subject": "Hi", "body": "x"}).status_code == 404
            assert client.post(f"{path}/tasks",
                               json={"title": "x", "due_at": "2030-01-01T10:00:00Z"}).status_code == 404
            assert client.post("/integrations/applications", json=imported).json()["status"] == "withdrawn"
            assert client.get("/candidates").json() == []
    finally:
        store.engine.dispose()


def test_erasure_refuses_when_a_screening_run_cannot_be_checked():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        with store._sessions.begin() as session:
            session.add(CandidateRecord(candidate_id="c1", tenant_id="local", created_at=datetime.now(timezone.utc),
                                        identity_encrypted=protect_payload({"name": "A", "email": "a@example.com"})))
        store.create_run(run_id="r1", actor_sub="x", job_title="x", backend="tfidf", blind=True, external_ai=False,
                         candidate_count=1, payload_encrypted="dev:not-json", retention_days=1)
        with TestClient(create_app(store)) as client:
            assert client.delete("/candidates/c1").status_code == 503
        with store._sessions() as session:
            assert session.get(CandidateRecord, "c1").deleted_at is None
    finally:
        store.engine.dispose()


def _candidate_with_runs(store, *contacts):
    with store._sessions.begin() as session:
        session.add(CandidateRecord(
            candidate_id="c1", tenant_id="local", created_at=datetime.now(timezone.utc),
            identity_encrypted=protect_payload({"name": "Jane Doe", "email": "jane@x.com", "phone": "+44 20 7946 0958"})))
    for number, contact in enumerate(contacts):
        store.create_run(
            run_id=f"r{number}", actor_sub="x", job_title="x", backend="tfidf", blind=True, external_ai=True,
            candidate_count=2, retention_days=1, payload_encrypted=protect_payload({
                "identities": {"a": contact, "b": {"name": "Bob Ray", "email": "bob@x.com"}},
                "redacted_documents": {"a": "Jane's text", "b": "Bob's text"}, "conversation": [], "result": {}}))


def _documents(store, run_id):
    return set(unprotect_payload(store.get_run(run_id, "x")["payload_encrypted"])["redacted_documents"])


def test_erasure_matches_tagged_emails_and_phones_and_asks_about_name_only_runs():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        _candidate_with_runs(store, {"name": "Jane Doe", "email": "jane+cv@x.com"},
                             {"name": "Jane A. Doe", "phone": "020 7946 0958"}, {"name": "Jane Doe"},
                             {"name": "Someone Else", "email": "else@x.com"})
        with TestClient(create_app(store)) as client:
            exported = client.get("/candidates/c1/export").json()
            assert [run["run_id"] for run in exported["screening_runs"]] == ["r0", "r1"]
            assert [run["run_id"] for run in exported["possible_screening_runs"]] == ["r2"]
            assert client.get("/candidates/c1/screening-matches").json() == {"matching_runs": 2, "name_only_runs": 1}
            assert client.delete("/candidates/c1").status_code == 409
            assert _documents(store, "r0") == {"a", "b"}  # nothing changed
            assert client.delete("/candidates/c1?name_matches=erase").status_code == 204
        assert [_documents(store, f"r{n}") for n in range(4)] == [{"b"}, {"b"}, {"b"}, {"a", "b"}]
    finally:
        store.engine.dispose()


def test_erasure_can_keep_name_only_runs():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        _candidate_with_runs(store, {"name": "Jane Doe"})
        assert store.delete_candidate_data("c1", "x", erase_name_matches=False)
        assert _documents(store, "r0") == {"a", "b"}
    finally:
        store.engine.dispose()


def test_chat_in_progress_cannot_restore_an_erased_resume():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        _candidate_with_runs(store, {"name": "Jane Doe", "email": "jane@x.com"})
        before = _documents(store, "r0")
        assert store.save_conversation("r0", "x", [{"role": "user", "content": "hi"}], before)
        assert store.delete_candidate_data("c1", "x")
        assert not store.save_conversation("r0", "x", [{"role": "user", "content": "Jane"}], before)
        payload = unprotect_payload(store.get_run("r0", "x")["payload_encrypted"])
        assert set(payload["redacted_documents"]) == {"b"} and payload["conversation"] == []
    finally:
        store.engine.dispose()


def test_an_expired_unreadable_run_does_not_block_erasure():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        _candidate_with_runs(store, {"name": "Bob"})
        with store._sessions.begin() as session:
            run = session.get(ScreeningRun, "r0")
            run.payload_encrypted, run.expires_at = "dev:not-json", datetime(2020, 1, 1, tzinfo=timezone.utc)
        assert store.delete_candidate_data("c1", "x")
        with store._sessions() as session:
            assert session.get(ScreeningRun, "r0") is None
    finally:
        store.engine.dispose()
