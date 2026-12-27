"""Run end-to-end tenant-isolation checks against a disposable PostgreSQL DB.

Required environment variables:
  RLS_TEST_MIGRATION_DATABASE_URL      table-owner/migration connection
  RLS_TEST_APP_DATABASE_URL            restricted recruitrag_app connection
  RLS_TEST_PROVISIONING_DATABASE_URL   restricted provisioning-function connection

The database name must end with ``_test``. The script upgrades it to head,
creates random fixture tenants, checks RLS through the application role, and
removes only its fixtures. It never accepts a production-named database.
"""

from __future__ import annotations

import os
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import delete, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from recruitrag import autopilot, hire  # noqa: E402
from recruitrag.storage import (  # noqa: E402
    Application,
    ApplicationAssessment,
    AuditEvent,
    AutomationRule,
    AutopilotSettings,
    BackgroundJob,
    BookingLink,
    CandidateCommunication,
    CandidateRecord,
    CandidateDocument,
    DocumentSkill,
    ExternalApplication,
    IntegrationConnector,
    IntegrationSyncRun,
    Interview,
    InterviewFeedback,
    Offer,
    PilotFeedback,
    RateLimitCounter,
    RecruitingTask,
    Requisition,
    RequisitionApproval,
    RequisitionConflict,
    RunStore,
    ScreeningRun,
    Tenant,
    TenantInvitation,
    TenantInvitationError,
    TenantMembership,
    TenantMembershipConflict,
    UserIdentity,
    WorkflowDefinition,
)
from recruitrag.privacy import identity_key_hash, protect_payload, unprotect_payload  # noqa: E402
from recruitrag.worker import process_one  # noqa: E402

FEATURE_MODELS = (
    AutomationRule, BackgroundJob, CandidateCommunication, ExternalApplication, IntegrationConnector,
    IntegrationSyncRun, Interview, InterviewFeedback, Offer, PilotFeedback, RateLimitCounter,
    RecruitingTask, ApplicationAssessment, AutopilotSettings, BookingLink,
)


def _exercise_features(store: RunStore, *, user_id: str, subject: str, requisition_id: str,
                       document_id: str) -> str:
    """Drive every tenant feature through the restricted role; returns the candidate used."""
    now = datetime.now(timezone.utc)
    identity = {"name": "Feature Check", "email": "feature-check@example.invalid", "phone": None}
    application = store.import_application(
        "rls-ats", "external-1", requisition_id, protect_payload(identity), subject,
        identity_key_hash(identity["email"]),
    )
    application_id, candidate_id = application["application_id"], application["candidate_id"]
    assert store.publish_workflow(
        "feature_check", [{"key": "new", "label": "New"}, {"key": "done", "label": "Done"}], subject, user_id,
    )["version"] == 1
    store.publish_automation_rule(
        "feature_check", "application.stage_changed", {"to_stage": "screen"},
        {"type": "create_task", "title": "Automated follow-up", "due_in_hours": 0}, subject, user_id,
    )
    store.transition_application(application_id, stage_key="screen", status="active", reason=None, actor_sub=subject)
    while process_one(store):
        pass
    assert {job["status"] for job in store.list_jobs()} == {"completed"}, store.list_jobs()
    assert [task["title"] for task in store.list_tasks(application_id)] == ["Automated follow-up"]

    interview = store.schedule_interview(
        application_id, "Interviewer", now + timedelta(days=1), now + timedelta(days=1, hours=1), ["Skill"], subject)
    store.reschedule_interview(
        interview["interview_id"], now + timedelta(days=2), now + timedelta(days=2, hours=1), subject)
    store.record_interview_feedback(interview["interview_id"], {"Skill": 4}, "Private notes", subject)
    task = store.create_task(application_id, "Call back", now + timedelta(days=1), subject)
    store.finish_task(task["task_id"], "completed", subject)
    offer = store.create_offer(application_id, protect_payload({"terms": "Terms"}), subject)
    store.update_offer(offer["offer_id"], "approved", subject)
    store.create_communication(application_id, "email", "Hello", protect_payload({"body": "Body"}), subject)
    connector = store.create_connector("rls-ats", "ats", "account", subject)
    assert store.run_connector_sync(connector["connector_id"], subject)["status"] == "completed"
    feedback = store.add_pilot_feedback("bug", "normal", "Feedback", subject)
    store.update_pilot_feedback(feedback["feedback_id"], "resolved", subject)
    # Concurrent requests must share one count: exactly the limit gets through.
    with ThreadPoolExecutor(8) as pool:
        outcomes = list(pool.map(lambda _: store.consume_rate_limits([("check", 5)], 3600, now), range(16)))
    assert outcomes.count(None) == 5, outcomes
    draft = store.create_requisition(
        requisition_id=uuid.uuid4().hex, actor_user_id=user_id, actor_sub=subject, title="Draft",
        description="A draft used to check edits.", department=None, location=None)
    assert store.update_requisition_details(
        draft["requisition_id"], title="Edited", description="Edited", department="Eng", location="Remote",
        employment_type="full_time", actor_sub=subject)["title"] == "Edited"
    run_id = uuid.uuid4().hex
    store.create_run(
        run_id=run_id, actor_sub=subject, job_title="Chat", backend="tfidf", blind=True, external_ai=True,
        candidate_count=1, payload_encrypted=protect_payload({"identities": {}, "redacted_documents": {"c": "x"}}),
        retention_days=1)
    assert store.save_conversation(run_id, subject, [{"role": "user"}], {"c"})
    assert not store.save_conversation(run_id, subject, [], {"c", "erased"})
    store.apply_stripe_event("evt_rls", "customer.subscription.created", {
        "id": f"sub_{run_id}", "customer": f"cus_{run_id}", "status": "active"}, store.organization_id, 1_700_000_000)
    assert store.billing_summary()["subscription"]["status"] == "active"
    assert store.review_document_extraction(
        document_id, {"skills": ["python"], "years_experience": 1, "education": [], "experience": []}, subject)
    return candidate_id


def _private_link(messages, page: str) -> str:
    bodies = [unprotect_payload(message.body_encrypted)["body"] for message in messages]
    return next(m.group(1) for body in bodies if (m := re.search(rf"/{page}/[^/]+/(\S+)", body)))


def _exercise_autopilot(store: RunStore, *, subject: str, requisition_id: str) -> list[str]:
    """Take two applicants from resume to interview, both wanting the same slot."""
    with store._sessions.begin() as session:
        requisition = session.get(Requisition, requisition_id)
        requisition.description = "Requirements:\n- Python\n- SQL"
    assert autopilot.save_settings(store, requisition_id, {
        **autopilot.DEFAULTS, "enabled": True, "advance_score": 1, "decline_score": 0, "interviewer": "Autopilot Check",
        "interviewer_email": "interviewer@example.invalid",
    }, subject)["enabled"]
    applications = []
    for number in range(2):
        identity = {"name": f"Autopilot Check{number}", "email": f"autopilot-{number}@example.invalid", "phone": None}
        content = protect_payload({"filename": "cv.txt", "text": "Developer 2018 - 2024\nPython and SQL services"})
        applications.append(store.create_application(
            requisition_id=requisition_id, application_id=uuid.uuid4().hex, candidate_id=uuid.uuid4().hex,
            identity_encrypted=protect_payload(identity), identity_key_hash=identity_key_hash(identity["email"]),
            source="rls-check", actor_sub=subject, document_content_encrypted=content,
            document_original_encrypted=content))
    with patch.dict(os.environ, {"SMTP_HOST": "smtp.example.invalid", "SMTP_FROM": "jobs@example.invalid"}), \
            patch("smtplib.SMTP") as smtp:
        # The database clock can run a moment behind this one, so a new job may not be due there yet.
        deadline = time.monotonic() + 5
        while store.organization_id not in store.tenants_with_work():
            assert time.monotonic() < deadline, store.list_jobs()
            time.sleep(0.05)
        assert store.oldest_due_job_seconds() > 0
        while process_one(store):
            pass
        assert store.organization_id not in store.tenants_with_work()
        # Each applicant is told the application arrived, then invited.
        assert smtp.return_value.__enter__.return_value.send_message.call_count == 4, store.list_jobs()
    tokens = []
    with store._sessions() as session:
        for application in applications:
            messages = session.scalars(select(CandidateCommunication).where(
                CandidateCommunication.application_id == application["application_id"])).all()
            assert {message.status for message in messages} == {"sent"}
            tokens.append(_private_link(messages, "book"))
    slot = datetime.fromisoformat(autopilot.booking_details(store, tokens[0])["slots"][0])

    def book(token: str) -> bool:
        try:
            return autopilot.book(store, token, slot) is not None
        except RequisitionConflict:
            return False

    with ThreadPoolExecutor(8) as pool:
        outcomes = list(pool.map(book, tokens * 4))
    assert outcomes.count(True) == 1, f"One slot was booked {outcomes.count(True)} times"
    ids = {application["application_id"] for application in applications}
    cards = [card for card in autopilot.board(store)["cards"] if card["application_id"] in ids]
    assert sorted(card["stage"] for card in cards) == ["interview", "screen"], cards
    assert autopilot.activity(store)["week"]["advanced"] == 2

    booked = next(card["application_id"] for card in cards if card["stage"] == "interview")

    def link(page: str) -> str:
        with store._sessions() as session:
            return _private_link(session.scalars(select(CandidateCommunication).where(
                CandidateCommunication.application_id == booked)).all(), page)

    scorecard = link("scorecard")
    criteria = hire.scorecard_details(store, scorecard)["criteria"]

    def once(work) -> bool:
        try:
            return bool(work())
        except RequisitionConflict:
            return False

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: once(lambda: hire.submit_scorecard(
            store, scorecard, {name: 4 for name in criteria}, "Notes", "yes")), range(4))) == 1
        assert sum(pool.map(lambda _: once(lambda: hire.send_offer(store, booked, "Terms", subject)), range(4))) == 1
        offer = link("offer")
        answers = list(pool.map(lambda accept: once(lambda: hire.answer_offer(store, offer, accept)), [True, False] * 2))
    assert any(answers)
    outcome = hire.offer_details(store, offer)["status"]
    closed = next(card for card in autopilot.board(store)["cards"] if card["application_id"] == booked)
    assert closed["status"] == {"accepted": "hired", "declined": "withdrawn"}[outcome], (closed["status"], outcome)
    return [application["candidate_id"] for application in applications]


def _required_url(variable: str):
    value = os.getenv(variable)
    if not value:
        raise RuntimeError(f"Set {variable} to a connection URL for the disposable RLS test database.")
    parsed = make_url(value)
    if not parsed.database or not parsed.database.lower().endswith("_test"):
        raise RuntimeError(f"{variable} must connect to a database whose name ends in '_test'.")
    return value, parsed


def main() -> None:
    migration_url, migration_address = _required_url("RLS_TEST_MIGRATION_DATABASE_URL")
    app_url, app_address = _required_url("RLS_TEST_APP_DATABASE_URL")
    provisioning_url, provisioning_address = _required_url("RLS_TEST_PROVISIONING_DATABASE_URL")
    if not (migration_address.database == app_address.database == provisioning_address.database):
        raise RuntimeError("All three connection URLs must target the same disposable test database.")
    if not (migration_address.host == app_address.host == provisioning_address.host):
        raise RuntimeError("All three connection URLs must target the same PostgreSQL server.")

    os.environ["MIGRATION_DATABASE_URL"] = migration_url
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(config, "head")

    migration_store = RunStore(migration_url, "rls-test-admin")
    app_store = RunStore(app_url, "unused-base-tenant")
    provisioner = RunStore(provisioning_url, "unused-base-tenant")
    suffix = uuid.uuid4().hex
    tenant_a = str(uuid.uuid4())
    tenant_b = str(uuid.uuid4())
    tenant_c = str(uuid.uuid4())
    subject_a = f"rls-check-a-{suffix}"
    subject_b = f"rls-check-b-{suffix}"
    subject_c = f"rls-check-c-{suffix}"
    subject_invitee = f"rls-check-invitee-{suffix}"
    now = datetime.now(timezone.utc)

    try:
        provisioner.create_tenant(tenant_a, f"rls-a-{suffix}", "RLS Test A")
        provisioner.create_tenant(tenant_b, f"rls-b-{suffix}", "RLS Test B")
        provisioner.grant_membership(
            issuer="https://rls-test.invalid/", subject=subject_a, email=None, tenant_id=tenant_a, role="admin"
        )
        provisioner.grant_membership(
            issuer="https://rls-test.invalid/", subject=subject_b, email=None, tenant_id=tenant_b, role="admin"
        )
        created_organization = app_store.create_organization_for_identity(
            tenant_id=tenant_c,
            slug=f"rls-c-{suffix}",
            display_name="RLS Self-Service Test",
            issuer="https://rls-test.invalid/",
            subject=subject_c,
            email=f"{suffix}@example.invalid",
        )
        assert created_organization["role"] == "admin"
        member_a = migration_store.membership_details(
            issuer="https://rls-test.invalid/", subject=subject_a, tenant_id=tenant_a
        )
        member_b = migration_store.membership_details(
            issuer="https://rls-test.invalid/", subject=subject_b, tenant_id=tenant_b
        )
        assert member_a and member_b
        member_c = app_store.membership_details(
            issuer="https://rls-test.invalid/", subject=subject_c, tenant_id=tenant_c
        )
        assert member_c
        assert app_store.organizations_for_identity(
            issuer="https://rls-test.invalid/", subject=subject_c
        )[0]["tenant_id"] == tenant_c

        invitation = app_store.for_tenant(tenant_c).create_tenant_invitation(
            f"invitee-{suffix}@example.invalid", "viewer", member_c["user_id"], subject_c
        )
        try:
            app_store.accept_tenant_invitation(
                invitation["token"],
                issuer="https://rls-test.invalid/",
                subject=subject_invitee,
                email=f"wrong-{suffix}@example.invalid",
            )
        except TenantInvitationError:
            pass
        else:
            raise AssertionError("PostgreSQL accepted an invitation for the wrong email.")
        accepted_invitation = app_store.accept_tenant_invitation(
            invitation["token"],
            issuer="https://rls-test.invalid/",
            subject=subject_invitee,
            email=f"invitee-{suffix}@example.invalid",
        )
        assert accepted_invitation["tenant_id"] == tenant_c
        assert app_store.membership_role(
            issuer="https://rls-test.invalid/", subject=subject_invitee, tenant_id=tenant_c
        ) == "viewer"
        try:
            app_store.accept_tenant_invitation(
                invitation["token"],
                issuer="https://rls-test.invalid/",
                subject=subject_invitee,
                email=f"invitee-{suffix}@example.invalid",
            )
        except TenantInvitationError:
            pass
        else:
            raise AssertionError("PostgreSQL allowed an invitation to be accepted twice.")

        invitee_membership = next(
            member for member in app_store.for_tenant(tenant_c).list_organization_members()
            if member["role"] == "viewer"
        )
        assert app_store.for_tenant(tenant_c).update_organization_membership(
            invitee_membership["membership_id"], role="recruiter", status=None, actor_sub=subject_c,
        )["role"] == "recruiter"
        admin_membership = next(
            member for member in app_store.for_tenant(tenant_c).list_organization_members()
            if member["role"] == "admin"
        )
        try:
            app_store.for_tenant(tenant_c).update_organization_membership(
                admin_membership["membership_id"], role="viewer", status=None, actor_sub=subject_c)
        except TenantMembershipConflict:
            pass
        else:
            raise AssertionError("The last administrator was demoted.")

        # Exercise normal app-role writes in both tenants.
        for tenant_id in (tenant_a, tenant_b):
            app_store.for_tenant(tenant_id).create_run(
                run_id=uuid.uuid4().hex,
                actor_sub="rls-test",
                job_title="RLS check",
                backend="tfidf",
                blind=True,
                external_ai=False,
                candidate_count=1,
                payload_encrypted=protect_payload({"identities": {}}),
                retention_days=30,
            )

        # Seed the remaining tenant-owned tables with the migration owner so
        # their SELECT policies are covered as well.
        requisition_ids = {}
        candidate_ids = {}
        with migration_store._sessions.begin() as session:
            for tenant_id, member in ((tenant_a, member_a), (tenant_b, member_b)):
                workflow_id = uuid.uuid4().hex
                requisition_id = uuid.uuid4().hex
                candidate_id = uuid.uuid4().hex
                requisition_ids[tenant_id] = requisition_id
                candidate_ids[tenant_id] = candidate_id
                session.add(
                    WorkflowDefinition(
                        workflow_id=workflow_id,
                        tenant_id=tenant_id,
                        workflow_key="rls-check",
                        version=1,
                        definition={"stages": [{"key": "applied", "label": "Applied"}, {"key": "screen", "label": "Screen"},
                                               {"key": "interview", "label": "Interview"}]},
                        status="published",
                        created_at=now,
                        created_by=member["user_id"],
                    )
                )
                session.flush()
                session.add(
                    Requisition(
                        requisition_id=requisition_id,
                        tenant_id=tenant_id,
                        title="RLS check",
                        description="A public test posting for tenant isolation checks.",
                        department=None,
                        location=None,
                        employment_type="full_time",
                        status="approved",
                        workflow_id=workflow_id,
                        created_by=member["user_id"],
                        created_at=now,
                        updated_at=now,
                    )
                )
                session.add(
                    CandidateRecord(
                        candidate_id=candidate_id,
                        tenant_id=tenant_id,
                        identity_encrypted="test-only",
                        created_at=now,
                    )
                )

                session.flush()
                session.add(
                    Application(
                        application_id=uuid.uuid4().hex,
                        tenant_id=tenant_id,
                        candidate_id=candidate_id,
                        requisition_id=requisition_id,
                        stage_key="applied",
                        status="active",
                        source="rls-test",
                        created_at=now,
                        updated_at=now,
                    )
                )

                session.add(
                    RequisitionApproval(
                        approval_id=uuid.uuid4().hex,
                        tenant_id=tenant_id,
                        requisition_id=requisition_id,
                        request_number=1,
                        status="pending",
                        requested_by=member["user_id"],
                        requested_at=now,
                    )
                )

        # Exercise candidate intake, recruiter identity reveal, stage updates,
        # and tenant isolation through the restricted application role.
        os.environ["RECRUITRAG_ENV"] = "test"
        tenant_a_requisition = requisition_ids[tenant_a]
        feature_candidates = {}
        autopilot_candidates = {}
        for tenant_id, subject in ((tenant_a, subject_a), (tenant_b, subject_b)):
            scoped = app_store.for_tenant(tenant_id)
            published = scoped.publish_requisition(requisition_ids[tenant_id], subject)
            assert published["published_at"] and published["public_slug"]
            assert scoped.get_public_job(published["public_slug"])
            assert app_store.for_tenant(tenant_b if tenant_id == tenant_a else tenant_a).get_public_job(
                published["public_slug"]
            ) is None
            document = scoped.add_candidate_document(
                candidate_ids[tenant_id],
                protect_payload({"filename": "resume.txt", "text": "Python and SQL"}),
                protect_payload({"data": "cmVzdW1l"}),
                subject,
                skills=["Python"],
            )
            assert document
            with scoped._sessions() as session:
                documents = session.scalars(select(CandidateDocument).where(
                    CandidateDocument.document_id == document["document_id"],
                )).all()
                assert len(documents) == 1
                assert documents[0].tenant_id == tenant_id
                skills = session.scalars(select(DocumentSkill).where(
                    DocumentSkill.document_id == document["document_id"],
                )).all()
                assert {skill.skill for skill in skills} == {"Python", "__literal_v1__"}
            feature_candidates[tenant_id] = _exercise_features(
                scoped, user_id=(member_a if tenant_id == tenant_a else member_b)["user_id"], subject=subject,
                requisition_id=requisition_ids[tenant_id], document_id=document["document_id"],
            )
            autopilot_candidates[tenant_id] = _exercise_autopilot(
                scoped, subject=subject, requisition_id=requisition_ids[tenant_id])

        candidate_identity = {"name": "Synthetic Applicant", "email": "applicant@example.invalid", "phone": None}
        created_application = app_store.for_tenant(tenant_a).create_application(
            requisition_id=tenant_a_requisition,
            application_id=uuid.uuid4().hex,
            candidate_id=uuid.uuid4().hex,
            identity_encrypted=protect_payload(candidate_identity),
            identity_key_hash=identity_key_hash(candidate_identity["email"]),
            source="rls-check",
            actor_sub=subject_a,
            consent_at=now,
            privacy_notice_version="recruitment-v1",
        )
        listed_applications = app_store.for_tenant(tenant_a).list_applications(tenant_a_requisition, subject_a)
        assert listed_applications
        assert any(row["application_id"] == created_application["application_id"] for row in listed_applications)
        assert "identity" not in created_application and "email" not in created_application
        encrypted_identity = app_store.for_tenant(tenant_a).get_application_identity(
            created_application["application_id"], subject_a
        )
        assert encrypted_identity and unprotect_payload(encrypted_identity) == candidate_identity
        changed_application = app_store.for_tenant(tenant_a).transition_application(
            created_application["application_id"], stage_key="screen", status="active",
            reason="Recruiter reviewed the application.", actor_sub=subject_a,
        )
        assert changed_application and changed_application["stage_key"] == "screen"
        assert app_store.for_tenant(tenant_b).list_applications(tenant_a_requisition, subject_b) is None
        duplicate_application = app_store.for_tenant(tenant_a).create_application(
            requisition_id=tenant_a_requisition,
            application_id=uuid.uuid4().hex,
            candidate_id=uuid.uuid4().hex,
            identity_encrypted=protect_payload(candidate_identity),
            identity_key_hash=identity_key_hash(candidate_identity["email"]),
            source="rls-check",
            actor_sub=subject_a,
        )
        assert duplicate_application and duplicate_application["duplicate"]
        assert duplicate_application["application_id"] == created_application["application_id"]

        # The application role must not be a superuser, bypass-RLS role, or
        # owner of the protected table.
        with app_store.for_tenant(tenant_a)._sessions() as session:
            role_state = session.execute(
                text(
                    "SELECT role.rolsuper, role.rolbypassrls, "
                    "pg_get_userbyid(table_.relowner) = current_user "
                    "FROM pg_roles AS role JOIN pg_class AS table_ ON table_.relname = 'screening_runs' "
                    "JOIN pg_namespace AS schema_ ON schema_.oid = table_.relnamespace "
                    "WHERE role.rolname = current_user AND schema_.nspname = 'public'"
                )
            ).one()
            assert role_state == (False, False, False), f"RLS app role is overprivileged: {role_state}"

        tenant_models = (
            TenantMembership, WorkflowDefinition, Requisition, CandidateRecord, Application,
            CandidateDocument, DocumentSkill, RequisitionApproval, *FEATURE_MODELS,
        )
        for tenant_id in (tenant_a, tenant_b):
            scoped = app_store.for_tenant(tenant_id)
            with scoped._sessions() as session:
                assert {row.tenant_id for row in session.scalars(select(Tenant)).all()} == {tenant_id}
                assert {row.organization_id for row in session.scalars(select(ScreeningRun)).all()} == {tenant_id}
                assert {row.organization_id for row in session.scalars(select(AuditEvent)).all()} == {tenant_id}
                for model in tenant_models:
                    assert {row.tenant_id for row in session.scalars(select(model)).all()} == {tenant_id}, model.__name__
                assert {row.subject for row in session.scalars(select(UserIdentity)).all()} == {
                    subject_a if tenant_id == tenant_a else subject_b
                }
                assert session.scalars(select(TenantInvitation)).all() == []

        # Every table carrying a tenant key must have row-level security, so a
        # future migration cannot add an unprotected one unnoticed.
        with migration_store._sessions() as session:
            unprotected = session.scalars(text(
                "SELECT DISTINCT table_.relname FROM pg_class AS table_ "
                "JOIN pg_namespace AS schema_ ON schema_.oid = table_.relnamespace "
                "JOIN pg_attribute AS column_ ON column_.attrelid = table_.oid AND NOT column_.attisdropped "
                "WHERE schema_.nspname = 'public' AND table_.relkind IN ('r', 'p') "
                "AND column_.attname IN ('tenant_id', 'organization_id') "
                "AND (NOT table_.relrowsecurity OR NOT EXISTS ("
                "SELECT 1 FROM pg_policy WHERE polrelid = table_.oid))"
            )).all()
            assert unprotected == [], f"Tenant tables without row-level security: {unprotected}"

        # Export and erasure run as the restricted role, and only within a tenant.
        candidate_a, candidate_b = feature_candidates[tenant_a], feature_candidates[tenant_b]
        scoped = app_store.for_tenant(tenant_a)
        assert scoped.export_candidate_data(candidate_b, subject_a) is None
        assert scoped.delete_candidate_data(candidate_b, subject_a) is False
        exported = scoped.export_candidate_data(candidate_a, subject_a)
        assert exported["interviews"][0]["feedback"]["notes"] == "Private notes"
        assert scoped.delete_candidate_data(candidate_a, subject_a)
        assert autopilot.board(scoped)["cards"] and scoped.delete_candidate_data(
            autopilot_candidates[tenant_b][0], subject_a) is False
        for candidate_id in autopilot_candidates[tenant_a]:
            assert scoped.export_candidate_data(candidate_id, subject_a)["assessments"]
            assert scoped.delete_candidate_data(candidate_id, subject_a)
        with scoped._sessions() as session:
            for model in (Interview, InterviewFeedback, CandidateCommunication, Offer, RecruitingTask,
                          ApplicationAssessment, BookingLink):
                assert session.scalars(select(model)).all() == [], model.__name__
        assert app_store.for_tenant(tenant_b).export_candidate_data(candidate_b, subject_b)["offers"]

        with app_store.for_tenant(tenant_c)._sessions() as session:
            scoped_invitations = session.scalars(select(TenantInvitation)).all()
            assert len(scoped_invitations) == 1
            assert scoped_invitations[0].tenant_id == tenant_c

        # A connection without transaction-local tenant context sees no tenant data.
        unscoped_sessions = sessionmaker(app_store.engine, expire_on_commit=False)
        with unscoped_sessions() as session:
            assert session.scalars(select(ScreeningRun)).all() == []
            assert session.scalars(select(Tenant)).all() == []
            assert session.scalars(select(TenantInvitation)).all() == []

        # A forged tenant value on an inserted row must fail at PostgreSQL RLS.
        try:
            with app_store.for_tenant(tenant_a)._sessions.begin() as session:
                session.add(
                    ScreeningRun(
                        run_id=uuid.uuid4().hex,
                        organization_id=tenant_b,
                        created_by="rls-test",
                        created_at=now,
                        expires_at=now,
                        job_title="forged",
                        backend="tfidf",
                        blind=True,
                        external_ai=False,
                        candidate_count=0,
                        payload_encrypted="test-payload",
                    )
                )
        except SQLAlchemyError as error:
            if "row-level security" not in str(error).lower():
                raise
        else:
            raise AssertionError("PostgreSQL accepted a cross-tenant insert; RLS is not enforcing WITH CHECK.")

        print("PASS: app role is restricted; tenant reads are isolated; no-context reads are empty; cross-tenant writes are blocked.")
    finally:
        # The migration/table owner bypasses RLS for exact fixture cleanup.
        with migration_store._sessions.begin() as session:
            tenant_ids = [tenant_a, tenant_b, tenant_c]
            subjects = [subject_a, subject_b, subject_c, subject_invitee]
            session.execute(delete(AuditEvent).where(AuditEvent.organization_id.in_(tenant_ids)))
            session.execute(delete(ScreeningRun).where(ScreeningRun.organization_id.in_(tenant_ids)))
            session.execute(delete(RequisitionApproval).where(RequisitionApproval.tenant_id.in_(tenant_ids)))
            session.execute(delete(BackgroundJob).where(BackgroundJob.tenant_id.in_(tenant_ids)))
            session.execute(delete(PilotFeedback).where(PilotFeedback.tenant_id.in_(tenant_ids)))
            session.execute(delete(TenantInvitation).where(TenantInvitation.tenant_id.in_(tenant_ids)))
            session.execute(delete(Tenant).where(Tenant.tenant_id.in_(tenant_ids)))
            session.execute(delete(UserIdentity).where(UserIdentity.subject.in_(subjects)))
        migration_store.engine.dispose()
        app_store.engine.dispose()
        provisioner.engine.dispose()


if __name__ == "__main__":
    main()
