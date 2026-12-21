from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from recruitrag.api import create_app
from recruitrag.storage import CandidateRecord, Requisition, RunStore, TenantMembership


def _create_requisition(store: RunStore, title: str, status: str = "draft") -> dict:
    with store._sessions() as session:
        member_id = session.scalar(
            select(TenantMembership.user_id).where(TenantMembership.tenant_id == store.organization_id)
        )
    requisition = store.create_requisition(
        requisition_id=uuid4().hex,
        actor_user_id=member_id,
        actor_sub="local-development",
        title=title,
        description="Build useful software with a collaborative engineering team.",
        department="Engineering",
        location="Remote",
        employment_type="full_time",
    )
    if status != "draft":
        with store._sessions.begin() as session:
            row = session.get(Requisition, requisition["requisition_id"])
            row.status = status
    return requisition


def _application_form(email: str = "ada@example.com") -> dict:
    return {
        "name": "Ada Example",
        "email": email,
        "phone": "+1 555 0100",
        "consent": "true",
    }


def _resume() -> tuple[str, bytes, str]:
    return ("resume.txt", b"Python engineer with SQL and cloud experience.", "text/plain")


def test_public_job_requires_approval_and_unpublishing_removes_listing(monkeypatch):
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    store = RunStore("sqlite://", "careers-test")
    store.create_schema()
    try:
        requisition = _create_requisition(store, "Platform Engineer")
        with TestClient(create_app(store)) as client:
            public_jobs = client.get("/public/careers-test/jobs")
            assert public_jobs.status_code == 200 and public_jobs.json() == []
            rejected_publish = client.post(f"/requisitions/{requisition['requisition_id']}/publish")
            assert rejected_publish.status_code == 409

            with store._sessions.begin() as session:
                session.get(Requisition, requisition["requisition_id"]).status = "approved"
            published = client.post(f"/requisitions/{requisition['requisition_id']}/publish")
            assert published.status_code == 200
            public_slug = published.json()["public_slug"]
            listing = client.get("/public/careers-test/jobs")
            assert [job["slug"] for job in listing.json()] == [public_slug]
            assert client.get(f"/public/careers-test/jobs/{public_slug}").status_code == 200

            assert client.post(f"/requisitions/{requisition['requisition_id']}/unpublish").status_code == 200
            assert client.get(f"/public/careers-test/jobs/{public_slug}").status_code == 404
    finally:
        store.engine.dispose()


def test_public_applications_deduplicate_candidates_and_keep_resume_private(monkeypatch):
    encryption_key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", encryption_key)
    store = RunStore("sqlite://", "careers-test")
    store.create_schema()
    try:
        first = _create_requisition(store, "Platform Engineer", "approved")
        second = _create_requisition(store, "Data Engineer", "approved")
        published_first = store.publish_requisition(first["requisition_id"], "local-development")
        published_second = store.publish_requisition(second["requisition_id"], "local-development")

        with TestClient(create_app(store)) as client:
            first_path = (
                f"/public/careers-test/jobs/{published_first['public_slug']}/applications"
            )
            initial = client.post(first_path, data=_application_form(), files={"resume": _resume()})
            assert initial.status_code == 201, initial.text
            application_id = initial.json()["application_id"]

            duplicate = client.post(
                first_path,
                data=_application_form("ADA@example.com"),
                files={"resume": _resume()},
            )
            assert duplicate.status_code == 200
            assert duplicate.json()["application_id"] == application_id
            assert duplicate.json()["duplicate"] is True

            second_path = (
                f"/public/careers-test/jobs/{published_second['public_slug']}/applications"
            )
            additional = client.post(second_path, data=_application_form(), files={"resume": _resume()})
            assert additional.status_code == 201
            assert additional.json()["application_id"] != application_id

            candidates = client.get("/candidates").json()
            assert len(candidates) == 1
            assert candidates[0]["application_count"] == 2
            candidate_id = candidates[0]["candidate_id"]
            profile = client.get(f"/candidates/{candidate_id}")
            assert profile.status_code == 200
            assert profile.json()["identity"]["email"] == "ada@example.com"
            assert len(profile.json()["applications"]) == 2
            documents = client.get(f"/candidates/{candidate_id}/documents")
            assert documents.status_code == 200 and len(documents.json()) == 2

            with store._sessions() as session:
                candidate = session.scalar(select(CandidateRecord).where(
                    CandidateRecord.candidate_id == candidate_id,
                ))
                assert candidate.identity_key_hash
                assert "ada@example.com" not in candidate.identity_encrypted
    finally:
        store.engine.dispose()


def test_public_application_requires_consent_and_valid_resume(monkeypatch):
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    store = RunStore("sqlite://", "careers-test")
    store.create_schema()
    try:
        requisition = _create_requisition(store, "Platform Engineer", "approved")
        published = store.publish_requisition(requisition["requisition_id"], "local-development")
        path = f"/public/careers-test/jobs/{published['public_slug']}/applications"
        with TestClient(create_app(store)) as client:
            no_consent = client.post(
                path,
                data={**_application_form(), "consent": "false"},
                files={"resume": _resume()},
            )
            assert no_consent.status_code == 422
            unsupported_file = client.post(
                path,
                data=_application_form(),
                files={"resume": ("resume.exe", b"no", "application/octet-stream")},
            )
            assert unsupported_file.status_code == 400
            assert client.get("/candidates").json() == []
    finally:
        store.engine.dispose()
