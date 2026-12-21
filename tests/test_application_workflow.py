"""Functional checks for the recruiter application lifecycle."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from recruitrag.storage import Requisition, RunStore, TenantMembership


def test_application_lifecycle():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    now = datetime.now(timezone.utc)
    requisition_id = uuid4().hex
    try:
        with store._sessions.begin() as session:
            member_id = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "local"))
            session.add(Requisition(
                requisition_id=requisition_id, tenant_id="local", title="Backend Engineer",
                status="approved", created_by=member_id, created_at=now, updated_at=now,
            ))
        created = store.create_application(
            requisition_id=requisition_id, application_id=uuid4().hex,
            candidate_id=uuid4().hex, identity_encrypted='dev:{"name":"Example Applicant"}',
            source="referral", actor_sub="local-development",
        )
        assert created["stage_key"] == "new"
        listed = store.list_applications(requisition_id, "local-development")
        assert [item["application_id"] for item in listed] == [created["application_id"]]
        changed = store.transition_application(
            created["application_id"], stage_key="interview", status="active",
            reason="Recruiter review completed", actor_sub="local-development",
        )
        assert changed["stage_key"] == "interview"
        closed = store.transition_application(
            created["application_id"], stage_key="interview", status="hired",
            reason=None, actor_sub="local-development",
        )
        assert closed["status"] == "hired"
    finally:
        store.engine.dispose()
