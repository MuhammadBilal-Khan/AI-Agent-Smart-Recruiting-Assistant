from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

from recruitrag.privacy import protect_payload
from recruitrag.storage import BackgroundJob, Requisition, RunStore, TenantMembership
from recruitrag.worker import process_one


def test_task_job_retry_and_completion():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        req = uuid4().hex
        with store._sessions.begin() as session:
            member = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "local"))
            session.add(Requisition(requisition_id=req, tenant_id="local", title="Engineer", status="approved",
                                    created_by=member, created_at=now, updated_at=now))
        app = store.create_application(requisition_id=req, candidate_id=uuid4().hex, application_id=uuid4().hex,
            identity_encrypted=protect_payload({"name": "Example"}), source=None, actor_sub="local-development")
        store.create_task(app["application_id"], "Review", now - timedelta(minutes=1), "local-development")
        job = store.claim_job()
        assert job and job["attempt"] == 1
        store.finish_job(job["job_id"], job["attempt"], False)
        assert store.claim_job() is None
        with store._sessions.begin() as session:
            row = session.get(BackgroundJob, job["job_id"])
            row.available_at = now - timedelta(seconds=1)
        assert process_one(store)
        assert not process_one(store)
        assert store.list_tasks(app["application_id"])[0]["reminded_at"]
        assert store.monthly_usage(now - timedelta(days=1), now + timedelta(days=1))["applications"] == 1
        store.create_task(app["application_id"], "Follow up", now - timedelta(minutes=1), "local-development")
        failed = store.claim_job()
        with store._sessions.begin() as session:
            session.get(BackgroundJob, failed["job_id"]).attempts = 5
        store.finish_job(failed["job_id"], 5, False)
        assert store.retry_job(failed["job_id"], "local-development")
        assert process_one(store)
    finally:
        store.engine.dispose()


def test_stage_automation_is_durable_and_idempotent():
    store = RunStore("sqlite://", "local")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        requisition_id = uuid4().hex
        with store._sessions.begin() as session:
            member = session.scalar(
                select(TenantMembership.user_id).where(TenantMembership.tenant_id == "local")
            )
            session.add(Requisition(
                requisition_id=requisition_id,
                tenant_id="local",
                title="Engineer",
                status="approved",
                created_by=member,
                created_at=now,
                updated_at=now,
            ))

        rule = store.publish_automation_rule(
            "screen_follow_up",
            "application.stage_changed",
            {"to_stage": "screen"},
            {"type": "create_task", "title": "Complete recruiter screen", "due_in_hours": 24},
            "local-development",
            member,
        )
        assert rule["condition"] == {"to_stage": "screen"}
        application = store.create_application(
            requisition_id=requisition_id,
            candidate_id=uuid4().hex,
            application_id=uuid4().hex,
            identity_encrypted=protect_payload({"name": "Example"}),
            source=None,
            actor_sub="local-development",
        )
        changed = store.transition_application(
            application["application_id"],
            stage_key="screen",
            status="active",
            reason=None,
            actor_sub="local-development",
        )
        assert changed["stage_key"] == "screen"

        job = store.claim_job()
        assert job and job["kind"] == "execute_automation"
        assert job["payload"]["title"] == "Complete recruiter screen"
        assert store.execute_automation(job["payload"]) == 1
        store.finish_job(job["job_id"], job["attempt"], True)

        tasks = store.list_tasks(application["application_id"])
        assert len(tasks) == 1
        assert tasks[0]["title"] == "Complete recruiter screen"

        assert len(store.list_tasks(application["application_id"])) == 1
        assert store.execute_automation(job["payload"]) == 0
    finally:
        store.engine.dispose()
