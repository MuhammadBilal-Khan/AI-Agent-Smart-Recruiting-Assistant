"""Functional checks for candidate document history and search."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from fastapi.testclient import TestClient

from recruitrag.api import create_app
from recruitrag.privacy import protect_payload, unprotect_payload
from recruitrag.storage import Requisition, RunStore, TenantMembership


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
