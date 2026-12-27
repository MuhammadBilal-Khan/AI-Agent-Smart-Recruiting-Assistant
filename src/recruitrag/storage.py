"""Organization-scoped persistence for encrypted screening runs and audit events."""

from __future__ import annotations

import os
import re
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, String, Text, UniqueConstraint, create_engine, delete, event, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.exc import SQLAlchemyError

from .privacy import comparable_email, protect_payload, same_person_name, unprotect_payload


MAX_ATTEMPTS = 5


class Base(DeclarativeBase):
    pass


class RequisitionConflict(Exception):
    """The requested requisition state transition is not valid."""


class RequisitionSelfApproval(Exception):
    """A requester attempted to approve their own requisition."""


class TenantMembershipConflict(Exception):
    """A membership change would leave a tenant without an active administrator."""


class TenantInvitationError(Exception):
    """An invitation is invalid, expired, or no longer available."""


@event.listens_for(Session, "after_begin")
def _set_transaction_tenant(session: Session, transaction, connection) -> None:
    """Set transaction-local tenant context for PostgreSQL RLS policies."""
    tenant_id = session.info.get("tenant_id")
    if tenant_id and connection.dialect.name == "postgresql":
        connection.execute(
            text("SELECT set_config('app.current_tenant', :tenant_id, true)"),
            {"tenant_id": tenant_id},
        )


class Tenant(Base):
    """A customer organization sharing the SaaS application."""

    __tablename__ = "tenants"

    tenant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserIdentity(Base):
    """Application identity keyed by the verified OIDC issuer and subject."""

    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_user_identity_issuer_subject"),)

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    issuer: Mapped[str] = mapped_column(String(500))
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TenantMembership(Base):
    """Tenant-scoped application role; identity-provider roles are not sufficient."""

    __tablename__ = "tenant_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_membership_tenant_user"),
    )

    membership_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_identities.user_id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TenantInvitation(Base):
    """A single-use, email-bound invitation to a tenant."""

    __tablename__ = "tenant_invitations"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_tenant_invitation_token_hash"),
        ForeignKeyConstraint(
            ["tenant_id", "invited_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_invitation_tenant_inviter",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')",
            name="ck_tenant_invitation_status",
        ),
        CheckConstraint(
            "role IN ('admin', 'recruiter', 'hiring_manager', 'interviewer', 'viewer')",
            name="ck_tenant_invitation_role",
        ),
        Index(
            "uq_tenant_invitation_pending_email",
            "tenant_id",
            "email",
            unique=True,
            sqlite_where=text("status = 'pending'"),
            postgresql_where=text("status = 'pending'"),
        ),
    )

    invitation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    invited_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowDefinition(Base):
    """Versioned, tenant-configurable recruiting stages and rules."""

    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "workflow_id", name="uq_workflow_tenant_id"),
        UniqueConstraint("tenant_id", "workflow_key", "version", name="uq_workflow_tenant_key_version"),
        ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_workflow_tenant_creator_membership",
        ),
    )

    workflow_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), index=True)
    workflow_key: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(36))


class AutomationRule(Base):
    """Organization-configured action triggered by a recruiting event."""

    __tablename__ = "automation_rules"
    __table_args__ = (
        UniqueConstraint("tenant_id", "rule_key", "version", name="uq_automation_tenant_key_version"),
        ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_automation_tenant_creator_membership",
        ),
    )

    rule_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), index=True)
    rule_key: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer)
    event: Mapped[str] = mapped_column(String(100))
    condition: Mapped[dict[str, Any]] = mapped_column(JSON)
    action: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(36))


class Requisition(Base):
    """An approved or in-progress hiring request owned by one tenant."""

    __tablename__ = "requisitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "requisition_id", name="uq_requisition_tenant_requisition"),
        Index(
            "uq_requisition_tenant_public_slug",
            "tenant_id",
            "public_slug",
            unique=True,
            sqlite_where=text("public_slug IS NOT NULL"),
            postgresql_where=text("public_slug IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "workflow_id"],
            ["workflow_definitions.tenant_id", "workflow_definitions.workflow_id"],
            name="fk_requisition_tenant_workflow",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_requisition_tenant_creator_membership",
        ),
    )

    requisition_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    department: Mapped[str | None] = mapped_column(String(200), nullable=True)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    employment_type: Mapped[str] = mapped_column(String(32), default="full_time")
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    public_slug: Mapped[str | None] = mapped_column(String(140), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    workflow_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CandidateRecord(Base):
    """Tenant-owned candidate identity stored separately from application evidence."""

    __tablename__ = "candidate_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "candidate_id", name="uq_candidate_tenant_candidate"),
        Index(
            "uq_candidate_records_tenant_identity_hash",
            "tenant_id",
            "identity_key_hash",
            unique=True,
            sqlite_where=text("identity_key_hash IS NOT NULL"),
            postgresql_where=text("identity_key_hash IS NOT NULL"),
        ),
    )

    candidate_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), index=True)
    identity_encrypted: Mapped[str] = mapped_column(Text)
    identity_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Application(Base):
    """A candidate's application to one requisition, with an explicit stage."""

    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "application_id", name="uq_application_tenant_application"),
        UniqueConstraint("tenant_id", "candidate_id", "requisition_id", name="uq_application_candidate_requisition"),
        ForeignKeyConstraint(
            ["tenant_id", "candidate_id"],
            ["candidate_records.tenant_id", "candidate_records.candidate_id"],
            ondelete="CASCADE",
            name="fk_application_tenant_candidate",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "requisition_id"],
            ["requisitions.tenant_id", "requisitions.requisition_id"],
            ondelete="CASCADE",
            name="fk_application_tenant_requisition",
        ),
    )

    application_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    candidate_id: Mapped[str] = mapped_column(String(36))
    requisition_id: Mapped[str] = mapped_column(String(36), index=True)
    stage_key: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    source: Mapped[str | None] = mapped_column(String(100), nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    privacy_notice_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CandidateDocument(Base):
    """A retained upload and its extracted text for a candidate."""

    __tablename__ = "candidate_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "candidate_id"],
            ["candidate_records.tenant_id", "candidate_records.candidate_id"],
            ondelete="CASCADE", name="fk_document_tenant_candidate",
        ),
    )

    document_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    candidate_id: Mapped[str] = mapped_column(String(36), index=True)
    content_encrypted: Mapped[str] = mapped_column(Text)
    original_encrypted: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DocumentSkill(Base):
    """Canonical skill mentions used for document search."""

    __tablename__ = "document_skills"
    __table_args__ = (Index("ix_document_skills_tenant_skill", "tenant_id", "skill"),)

    document_id: Mapped[str] = mapped_column(ForeignKey("candidate_documents.document_id", ondelete="CASCADE"), primary_key=True)
    skill: Mapped[str] = mapped_column(String(100), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36))


LITERAL_INDEX_VERSION = "__literal_v1__"


class Interview(Base):
    """A scheduled interview for an application."""

    __tablename__ = "interviews"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
        ondelete="CASCADE", name="fk_interview_tenant_application",
    ),)

    interview_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    application_id: Mapped[str] = mapped_column(String(36), index=True)
    interviewer: Mapped[str] = mapped_column(String(200))
    criteria: Mapped[list[str]] = mapped_column(JSON)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    interviewer_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    meeting_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    scorecard_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)


class InterviewFeedback(Base):
    __tablename__ = "interview_feedback"

    interview_id: Mapped[str] = mapped_column(ForeignKey("interviews.interview_id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    ratings: Mapped[dict[str, int]] = mapped_column(JSON)
    notes: Mapped[str] = mapped_column(Text)
    recorded_by: Mapped[str] = mapped_column(String(255))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recommendation: Mapped[str | None] = mapped_column(String(10), nullable=True)


class CandidateCommunication(Base):
    __tablename__ = "candidate_communications"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
        ondelete="CASCADE", name="fk_communication_tenant_application",
    ),)

    communication_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    application_id: Mapped[str] = mapped_column(String(36), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(200))
    body_encrypted: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Empty for the candidate; set when the message goes to someone else, such as the interviewer.
    recipient_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    interview_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class RecruitingTask(Base):
    __tablename__ = "recruiting_tasks"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
        ondelete="CASCADE", name="fk_task_tenant_application",
    ),)

    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    application_id: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(200))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Offer(Base):
    __tablename__ = "offers"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
        ondelete="CASCADE", name="fk_offer_tenant_application",
    ),)
    offer_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    application_id: Mapped[str] = mapped_column(String(36), index=True)
    terms_encrypted: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BackgroundJob(Base):
    __tablename__ = "background_jobs"
    __table_args__ = (UniqueConstraint("tenant_id", "dedup_key", name="uq_job_tenant_dedup"),)
    job_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    dedup_key: Mapped[str] = mapped_column(String(150))
    kind: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ExternalApplication(Base):
    """An imported application reference from an external recruiting system."""
    __tablename__ = "external_applications"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
        ondelete="CASCADE", name="fk_external_tenant_application",
    ),)
    tenant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    provider: Mapped[str] = mapped_column(String(100), primary_key=True)
    external_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    application_id: Mapped[str] = mapped_column(String(36))


class IntegrationConnector(Base):
    __tablename__ = "integration_connectors"
    connector_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    provider: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(20))
    external_account: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    sync_cursor: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IntegrationSyncRun(Base):
    __tablename__ = "integration_sync_runs"
    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    connector_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(20))
    reconciled_count: Mapped[int] = mapped_column(Integer, default=0)
    imported_count: Mapped[int] = mapped_column(Integer, default=0)
    exported_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BillingAccount(Base):
    __tablename__ = "billing_accounts"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), primary_key=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    stripe_price_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    subscription_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    subscription_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BillingInvoice(Base):
    __tablename__ = "billing_invoices"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id"], ["billing_accounts.tenant_id"], ondelete="CASCADE",
        name="fk_billing_invoice_tenant",
    ),)
    tenant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    stripe_invoice_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    status: Mapped[str] = mapped_column(String(30))
    amount_due: Mapped[int] = mapped_column(Integer)
    amount_paid: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    hosted_invoice_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    invoice_pdf: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UnreadableScreeningRun(ValueError):
    """A saved run could not be decrypted, so a complete export or erasure cannot be promised."""


class PossibleScreeningMatches(ValueError):
    """Saved runs name the same person under other contact details; an administrator must decide."""


class StripeWebhookEvent(Base):
    __tablename__ = "stripe_webhook_events"
    tenant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RateLimitCounter(Base):
    """Requests counted in one fixed time window for one hashed client or organization."""

    __tablename__ = "rate_limit_counters"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.tenant_id", ondelete="CASCADE"), primary_key=True)
    bucket: Mapped[str] = mapped_column(String(100), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)


class AutopilotSettings(Base):
    """When one requisition may move candidates forward, and when its interviewer is free."""

    __tablename__ = "autopilot_settings"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id", "requisition_id"], ["requisitions.tenant_id", "requisitions.requisition_id"],
        ondelete="CASCADE", name="fk_autopilot_tenant_requisition",
    ),)
    requisition_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    advance_score: Mapped[int] = mapped_column(Integer)
    decline_score: Mapped[int] = mapped_column(Integer)
    interviewer: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64))
    weekdays: Mapped[list[int]] = mapped_column(JSON)
    start_hour: Mapped[int] = mapped_column(Integer)
    end_hour: Mapped[int] = mapped_column(Integer)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    interviewer_email: Mapped[str] = mapped_column(String(320), default="", server_default="")
    meeting_link: Mapped[str] = mapped_column(String(500), default="", server_default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ApplicationAssessment(Base):
    """The scored evidence for one application, and what was done with it."""

    __tablename__ = "application_assessments"
    __table_args__ = (ForeignKeyConstraint(
        ["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
        ondelete="CASCADE", name="fk_assessment_tenant_application",
    ),)
    application_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recommendation: Mapped[str] = mapped_column(String(20))
    outcome: Mapped[str] = mapped_column(String(20))
    details_encrypted: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class BookingLink(Base):
    """A candidate's private link for choosing an interview time; only its hash is stored."""

    __tablename__ = "booking_links"
    __table_args__ = (
        UniqueConstraint("tenant_id", "application_id", name="uq_booking_tenant_application"),
        ForeignKeyConstraint(
            ["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
            ondelete="CASCADE", name="fk_booking_tenant_application",
        ),
    )
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36))
    application_id: Mapped[str] = mapped_column(String(36))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    interview_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PilotFeedback(Base):
    __tablename__ = "pilot_feedback"
    feedback_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    category: Mapped[str] = mapped_column(String(30))
    priority: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    submitted_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RequisitionApproval(Base):
    """Auditable approval request and its single recorded decision."""

    __tablename__ = "requisition_approvals"
    __table_args__ = (
        UniqueConstraint("tenant_id", "approval_id", name="uq_approval_tenant_approval"),
        UniqueConstraint("tenant_id", "requisition_id", "request_number", name="uq_approval_request_number"),
        CheckConstraint("request_number > 0", name="ck_requisition_approval_request_number"),
        CheckConstraint(
            "(status = 'pending' AND decided_by IS NULL AND decided_at IS NULL) OR "
            "(status IN ('approved', 'rejected') AND decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="ck_requisition_approval_decision_fields",
        ),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_requisition_approval_status"),
        ForeignKeyConstraint(
            ["tenant_id", "requisition_id"],
            ["requisitions.tenant_id", "requisitions.requisition_id"],
            ondelete="CASCADE",
            name="fk_approval_tenant_requisition",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "requested_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_approval_tenant_requester",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "decided_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_approval_tenant_decider",
        ),
    )

    approval_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    requisition_id: Mapped[str] = mapped_column(String(36), index=True)
    request_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    requested_by: Mapped[str] = mapped_column(String(36))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class ScreeningRun(Base):
    __tablename__ = "screening_runs"

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(128), index=True)
    created_by: Mapped[str] = mapped_column(String(255), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    job_title: Mapped[str] = mapped_column(String(500))
    backend: Mapped[str] = mapped_column(String(40))
    blind: Mapped[bool] = mapped_column(Boolean)
    external_ai: Mapped[bool] = mapped_column(Boolean)
    candidate_count: Mapped[int] = mapped_column(Integer)
    payload_encrypted: Mapped[str] = mapped_column(Text)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    event_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(128), index=True)
    actor_sub: Mapped[str] = mapped_column(String(255), index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class RunStore:
    def __init__(self, database_url: str, organization_id: str = "default") -> None:
        connect_args: dict[str, Any] = {}
        engine_options: dict[str, Any] = {"pool_pre_ping": True}
        if database_url in {"sqlite://", "sqlite:///:memory:"}:
            connect_args["check_same_thread"] = False
            engine_options["poolclass"] = StaticPool
        elif database_url.startswith("sqlite:"):
            connect_args["check_same_thread"] = False
        if database_url.startswith("postgres://"):
            database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
        elif database_url.startswith("postgresql://"):
            database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

        self.organization_id = organization_id
        self.engine = create_engine(database_url, connect_args=connect_args, **engine_options)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False, info={"tenant_id": organization_id})

    def create_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        if os.getenv("RECRUITRAG_ENV", "development").lower() in {"development", "test"}:
            self.ensure_local_membership()

    def for_tenant(self, tenant_id: str) -> RunStore:
        """Return a cheap store view sharing the engine but scoped to one tenant."""
        if not tenant_id or len(tenant_id) > 36:
            raise ValueError("Tenant IDs must be between 1 and 36 characters.")
        scoped = object.__new__(RunStore)
        scoped.organization_id = tenant_id
        scoped.engine = self.engine
        scoped._sessions = sessionmaker(self.engine, expire_on_commit=False, info={"tenant_id": tenant_id})
        return scoped

    def ensure_local_membership(self) -> None:
        """Seed an isolated local-only tenant so development never needs real data."""
        tenant_id = self.organization_id
        if not tenant_id or len(tenant_id) > 36:
            raise ValueError("The local ORGANIZATION_ID must be between 1 and 36 characters.")
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            tenant = session.get(Tenant, tenant_id)
            if tenant is None:
                slug = re.sub(r"[^a-z0-9-]+", "-", tenant_id.lower()).strip("-") or "local"
                session.add(Tenant(tenant_id=tenant_id, slug=slug[:100], display_name="Local development", status="active", created_at=now))
                session.flush()
            identity = session.scalar(
                select(UserIdentity).where(UserIdentity.issuer == "local", UserIdentity.subject == "local-development")
            )
            if identity is None:
                identity = UserIdentity(
                    user_id=uuid.uuid4().hex,
                    issuer="local",
                    subject="local-development",
                    email=None,
                    created_at=now,
                )
                session.add(identity)
                session.flush()
            membership = session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tenant_id,
                    TenantMembership.user_id == identity.user_id,
                )
            )
            if membership is None:
                session.add(
                    TenantMembership(
                        membership_id=uuid.uuid4().hex,
                        tenant_id=tenant_id,
                        user_id=identity.user_id,
                        role="admin",
                        status="active",
                        created_at=now,
                    )
                )

    def create_tenant(self, tenant_id: str, slug: str, display_name: str) -> None:
        """Provision a tenant through a trusted operator workflow."""
        if self.engine.dialect.name == "postgresql":
            with self._sessions.begin() as session:
                session.execute(
                    text("SELECT public.create_tenant(:tenant_id, :slug, :display_name)"),
                    {"tenant_id": tenant_id, "slug": slug, "display_name": display_name},
                )
            return
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            session.add(Tenant(tenant_id=tenant_id, slug=slug, display_name=display_name, status="active", created_at=now))

    def create_organization_for_identity(
        self, *, tenant_id: str, slug: str, display_name: str, issuer: str, subject: str, email: str,
    ) -> dict[str, str]:
        """Create a workspace and grant its verified creator the initial admin role."""
        normalized_email = email.strip().casefold()
        if self.engine.dialect.name == "postgresql":
            with self._sessions.begin() as session:
                row = session.execute(
                    text(
                        "SELECT * FROM public.create_organization_for_identity("
                        ":tenant_id, :slug, :display_name, :issuer, :subject, :email)"
                    ),
                    {
                        "tenant_id": tenant_id,
                        "slug": slug,
                        "display_name": display_name,
                        "issuer": issuer,
                        "subject": subject,
                        "email": normalized_email,
                    },
                ).mappings().one()
                return dict(row)
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            identity = session.scalar(
                select(UserIdentity).where(UserIdentity.issuer == issuer, UserIdentity.subject == subject)
            )
            if identity is None:
                identity = UserIdentity(
                    user_id=uuid.uuid4().hex,
                    issuer=issuer,
                    subject=subject,
                    email=normalized_email,
                    created_at=now,
                )
                session.add(identity)
                session.flush()
            else:
                identity.email = normalized_email
            session.add(
                Tenant(
                    tenant_id=tenant_id,
                    slug=slug,
                    display_name=display_name,
                    status="active",
                    created_at=now,
                )
            )
            session.flush()
            session.add(
                TenantMembership(
                    membership_id=uuid.uuid4().hex,
                    tenant_id=tenant_id,
                    user_id=identity.user_id,
                    role="admin",
                    status="active",
                    created_at=now,
                )
            )
            self._add_event(session, subject, "tenant.organization_created", None, {
                "tenant_id": tenant_id,
                "slug": slug,
            })
            return {
                "tenant_id": tenant_id,
                "slug": slug,
                "display_name": display_name,
                "role": "admin",
            }

    def grant_membership(self, *, issuer: str, subject: str, email: str | None, tenant_id: str, role: str) -> None:
        """Provision a verified identity's tenant role through a trusted operator workflow."""
        if role not in {"admin", "recruiter", "hiring_manager", "interviewer", "viewer"}:
            raise ValueError("Unknown tenant role.")
        if self.engine.dialect.name == "postgresql":
            with self._sessions.begin() as session:
                session.execute(
                    text(
                        "SELECT public.grant_tenant_membership(:membership_id, :user_id, :issuer, "
                        ":subject, :email, :tenant_id, :role)"
                    ),
                    {
                        "membership_id": uuid.uuid4().hex,
                        "user_id": uuid.uuid4().hex,
                        "issuer": issuer,
                        "subject": subject,
                        "email": email,
                        "tenant_id": tenant_id,
                        "role": role,
                    },
                )
            return
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            identity = session.scalar(select(UserIdentity).where(UserIdentity.issuer == issuer, UserIdentity.subject == subject))
            if identity is None:
                identity = UserIdentity(user_id=uuid.uuid4().hex, issuer=issuer, subject=subject, email=email, created_at=now)
                session.add(identity)
                session.flush()
            else:
                identity.email = email
            membership = session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == tenant_id,
                    TenantMembership.user_id == identity.user_id,
                )
            )
            if membership is None:
                session.add(
                    TenantMembership(
                        membership_id=uuid.uuid4().hex,
                        tenant_id=tenant_id,
                        user_id=identity.user_id,
                        role=role,
                        status="active",
                        created_at=now,
                    )
                )
            else:
                membership.role = role
                membership.status = "active"

    def membership_role(self, *, issuer: str, subject: str, tenant_id: str) -> str | None:
        membership = self.membership_details(issuer=issuer, subject=subject, tenant_id=tenant_id)
        return membership["role"] if membership else None

    def membership_details(self, *, issuer: str, subject: str, tenant_id: str) -> dict[str, str] | None:
        tenant_store = self.for_tenant(tenant_id)
        with tenant_store._sessions() as session:
            row = session.execute(
                select(UserIdentity.user_id, TenantMembership.role)
                .join(UserIdentity, UserIdentity.user_id == TenantMembership.user_id)
                .join(Tenant, Tenant.tenant_id == TenantMembership.tenant_id)
                .where(
                    UserIdentity.issuer == issuer,
                    UserIdentity.subject == subject,
                    TenantMembership.tenant_id == tenant_id,
                    TenantMembership.status == "active",
                    Tenant.status == "active",
                )
            ).first()
            return {"user_id": row.user_id, "role": row.role} if row else None

    def organizations_for_identity(self, *, issuer: str, subject: str) -> list[dict[str, str]]:
        if self.engine.dialect.name == "postgresql":
            with self._sessions() as session:
                rows = session.execute(
                    text("SELECT * FROM public.list_user_organizations(:issuer, :subject)"),
                    {"issuer": issuer, "subject": subject},
                )
                return [dict(row._mapping) for row in rows]
        with self._sessions() as session:
            rows = session.execute(
                select(Tenant.tenant_id, Tenant.slug, Tenant.display_name, TenantMembership.role)
                .join(TenantMembership, TenantMembership.tenant_id == Tenant.tenant_id)
                .join(UserIdentity, UserIdentity.user_id == TenantMembership.user_id)
                .where(
                    UserIdentity.issuer == issuer,
                    UserIdentity.subject == subject,
                    TenantMembership.status == "active",
                    Tenant.status == "active",
                )
                .order_by(Tenant.display_name, Tenant.tenant_id)
            )
            return [dict(row._mapping) for row in rows]

    def list_organization_members(self) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.execute(
                select(
                    TenantMembership.membership_id,
                    TenantMembership.user_id,
                    UserIdentity.email,
                    TenantMembership.role,
                    TenantMembership.status,
                    TenantMembership.created_at,
                )
                .join(UserIdentity, UserIdentity.user_id == TenantMembership.user_id)
                .where(TenantMembership.tenant_id == self.organization_id)
                .order_by(TenantMembership.created_at, TenantMembership.membership_id)
            )
            return [
                {
                    "membership_id": row.membership_id,
                    "user_id": row.user_id,
                    "email": row.email,
                    "role": row.role,
                    "status": row.status,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]

    def update_organization_membership(
        self, membership_id: str, *, role: str | None, status: str | None, actor_sub: str,
    ) -> dict[str, Any] | None:
        allowed_roles = {"admin", "recruiter", "hiring_manager", "interviewer", "viewer"}
        if role is not None and role not in allowed_roles:
            raise ValueError("Unknown tenant role.")
        if status is not None and status not in {"active", "inactive"}:
            raise ValueError("Unknown membership status.")
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            # Lock the administrators, in a stable order, so two concurrent
            # demotions cannot leave the organization without one.
            session.scalars(
                select(TenantMembership.membership_id)
                .where(
                    TenantMembership.tenant_id == self.organization_id,
                    TenantMembership.role == "admin",
                    TenantMembership.status == "active",
                )
                .order_by(TenantMembership.membership_id)
                .with_for_update()
            ).all()
            membership = session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == self.organization_id,
                    TenantMembership.membership_id == membership_id,
                )
            )
            if membership is None:
                return None
            next_role = role if role is not None else membership.role
            next_status = status if status is not None else membership.status
            if membership.role == "admin" and membership.status == "active" and (
                next_role != "admin" or next_status != "active"
            ):
                other_admins = session.scalar(
                    select(func.count()).select_from(TenantMembership).where(
                        TenantMembership.tenant_id == self.organization_id,
                        TenantMembership.role == "admin",
                        TenantMembership.status == "active",
                        TenantMembership.membership_id != membership_id,
                    )
                ) or 0
                if other_admins == 0:
                    raise TenantMembershipConflict(
                        "The last active administrator cannot be deactivated or demoted."
                    )
            membership.role = next_role
            membership.status = next_status
            self._add_event(session, actor_sub, "tenant.membership_updated", None, {
                "membership_id": membership.membership_id,
                "role": membership.role,
                "status": membership.status,
            })
            return {
                "membership_id": membership.membership_id,
                "user_id": membership.user_id,
                "role": membership.role,
                "status": membership.status,
            }

    def create_tenant_invitation(
        self, email: str, role: str, invited_by: str, actor_sub: str,
    ) -> dict[str, Any]:
        if role not in {"admin", "recruiter", "hiring_manager", "interviewer", "viewer"}:
            raise ValueError("Unknown tenant role.")
        normalized_email = email.strip().casefold()
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(days=7)
        with self._sessions.begin() as session:
            session.execute(
                update(TenantInvitation)
                .where(
                    TenantInvitation.tenant_id == self.organization_id,
                    TenantInvitation.status == "pending",
                    TenantInvitation.expires_at <= now,
                )
                .values(status="expired")
            )
            tenant = session.scalar(
                select(Tenant).where(
                    Tenant.tenant_id == self.organization_id,
                    Tenant.status == "active",
                )
            )
            if tenant is None:
                raise TenantInvitationError("The organization is not active.")
            duplicate = session.scalar(
                select(TenantInvitation.invitation_id).where(
                    TenantInvitation.tenant_id == self.organization_id,
                    TenantInvitation.email == normalized_email,
                    TenantInvitation.status == "pending",
                    TenantInvitation.expires_at > now,
                )
            )
            if duplicate is not None:
                raise TenantInvitationError("A pending invitation already exists for this email.")
            invitation = TenantInvitation(
                invitation_id=uuid.uuid4().hex,
                tenant_id=self.organization_id,
                email=normalized_email,
                role=role,
                token_hash=hashlib.sha256(token.encode("ascii")).hexdigest(),
                status="pending",
                invited_by=invited_by,
                created_at=now,
                expires_at=expires_at,
            )
            session.add(invitation)
            self._add_event(session, actor_sub, "tenant.invitation_created", None, {
                "invitation_id": invitation.invitation_id,
                "role": role,
            })
            return {
                "invitation_id": invitation.invitation_id,
                "email": invitation.email,
                "role": invitation.role,
                "status": invitation.status,
                "expires_at": invitation.expires_at.isoformat(),
                "token": token,
            }

    def list_tenant_invitations(self) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            session.execute(
                update(TenantInvitation)
                .where(
                    TenantInvitation.tenant_id == self.organization_id,
                    TenantInvitation.status == "pending",
                    TenantInvitation.expires_at <= now,
                )
                .values(status="expired")
            )
            rows = session.scalars(
                select(TenantInvitation)
                .where(
                    TenantInvitation.tenant_id == self.organization_id,
                    TenantInvitation.status == "pending",
                )
                .order_by(TenantInvitation.created_at.desc())
            ).all()
            return [
                {
                    "invitation_id": row.invitation_id,
                    "email": row.email,
                    "role": row.role,
                    "status": row.status,
                    "created_at": row.created_at.isoformat(),
                    "expires_at": row.expires_at.isoformat(),
                }
                for row in rows
            ]

    def revoke_tenant_invitation(self, invitation_id: str, actor_sub: str) -> bool:
        with self._sessions.begin() as session:
            invitation = session.scalar(
                select(TenantInvitation).where(
                    TenantInvitation.tenant_id == self.organization_id,
                    TenantInvitation.invitation_id == invitation_id,
                    TenantInvitation.status == "pending",
                )
            )
            if invitation is None:
                return False
            invitation.status = "revoked"
            self._add_event(session, actor_sub, "tenant.invitation_revoked", None, {
                "invitation_id": invitation.invitation_id,
            })
            return True

    def accept_tenant_invitation(
        self, token: str, *, issuer: str, subject: str, email: str,
    ) -> dict[str, str]:
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        normalized_email = email.strip().casefold()
        if self.engine.dialect.name == "postgresql":
            try:
                with self._sessions.begin() as session:
                    row = session.execute(
                        text(
                            "SELECT * FROM public.accept_tenant_invitation("
                            ":token_hash, :issuer, :subject, :email)"
                        ),
                        {
                            "token_hash": token_hash,
                            "issuer": issuer,
                            "subject": subject,
                            "email": normalized_email,
                        },
                    ).mappings().first()
                    if row is None:
                        raise TenantInvitationError("The invitation is invalid or expired.")
                    return dict(row)
            except SQLAlchemyError as error:
                original = error.orig
                sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
                if sqlstate in {"22023", "23505"}:
                    raise TenantInvitationError("The invitation is invalid, expired, or already used.") from error
                raise
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            invitation = session.scalar(
                select(TenantInvitation)
                .where(TenantInvitation.token_hash == token_hash)
                .with_for_update()
            )
            if (
                invitation is None
                or invitation.status != "pending"
                or invitation.email != normalized_email
            ):
                raise TenantInvitationError("The invitation is invalid or expired.")
            expires_at = invitation.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= now:
                raise TenantInvitationError("The invitation is invalid or expired.")
            tenant = session.scalar(
                select(Tenant).where(
                    Tenant.tenant_id == invitation.tenant_id,
                    Tenant.status == "active",
                )
            )
            if tenant is None:
                raise TenantInvitationError("The organization is not active.")
            identity = session.scalar(
                select(UserIdentity).where(
                    UserIdentity.issuer == issuer,
                    UserIdentity.subject == subject,
                )
            )
            if identity is None:
                identity = UserIdentity(
                    user_id=uuid.uuid4().hex,
                    issuer=issuer,
                    subject=subject,
                    email=normalized_email,
                    created_at=now,
                )
                session.add(identity)
                session.flush()
            else:
                identity.email = normalized_email
            membership = session.scalar(
                select(TenantMembership).where(
                    TenantMembership.tenant_id == invitation.tenant_id,
                    TenantMembership.user_id == identity.user_id,
                )
            )
            if membership is None:
                session.add(
                    TenantMembership(
                        membership_id=uuid.uuid4().hex,
                        tenant_id=invitation.tenant_id,
                        user_id=identity.user_id,
                        role=invitation.role,
                        status="active",
                        created_at=now,
                    )
                )
            elif membership.status == "active":
                raise TenantInvitationError("You already have active organization access.")
            else:
                membership.role = invitation.role
                membership.status = "active"
            invitation.status = "accepted"
            invitation.accepted_at = now
            self._add_event(session, subject, "tenant.invitation_accepted", None, {
                "invitation_id": invitation.invitation_id,
                "role": invitation.role,
            })
            return {
                "tenant_id": tenant.tenant_id,
                "display_name": tenant.display_name,
                "role": invitation.role,
            }

    def create_requisition(
        self,
        *,
        requisition_id: str,
        actor_user_id: str,
        actor_sub: str,
        title: str,
        description: str = "",
        department: str | None,
        location: str | None,
        employment_type: str = "full_time",
        workflow_id: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        requisition = Requisition(
            requisition_id=requisition_id,
            tenant_id=self.organization_id,
            title=title,
            description=description,
            department=department,
            location=location,
            employment_type=employment_type,
            status="draft",
            workflow_id=workflow_id,
            created_by=actor_user_id,
            created_at=now,
            updated_at=now,
        )
        with self._sessions.begin() as session:
            if workflow_id is not None:
                workflow = session.scalar(select(WorkflowDefinition).where(
                    WorkflowDefinition.workflow_id == workflow_id,
                    WorkflowDefinition.tenant_id == self.organization_id,
                    WorkflowDefinition.status == "published",
                ))
                if workflow is None:
                    raise ValueError("Select a published recruiting workflow.")
            session.add(requisition)
            session.flush()
            self._add_event(
                session,
                actor_sub,
                "requisition.created",
                None,
                {"requisition_id": requisition_id, "title": title},
            )
            return self._requisition_dict(requisition)

    def update_requisition_details(
        self,
        requisition_id: str,
        *,
        title: str,
        description: str,
        department: str | None,
        location: str | None,
        employment_type: str,
        actor_sub: str,
    ) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            requisition = session.scalar(select(Requisition).where(
                Requisition.tenant_id == self.organization_id,
                Requisition.requisition_id == requisition_id,
            ).with_for_update())
            if requisition is None:
                return None
            if requisition.status != "draft" or requisition.published_at is not None:
                raise RequisitionConflict("Only draft requisitions can be edited.")
            requisition.title = title
            requisition.description = description
            requisition.department = department
            requisition.location = location
            requisition.employment_type = employment_type
            requisition.updated_at = datetime.now(timezone.utc)
            self._add_event(session, actor_sub, "requisition.updated", None, {
                "requisition_id": requisition_id,
            })
            return self._requisition_dict(requisition)

    def publish_requisition(self, requisition_id: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            requisition = session.scalar(select(Requisition).where(
                Requisition.tenant_id == self.organization_id,
                Requisition.requisition_id == requisition_id,
            ).with_for_update())
            if requisition is None:
                return None
            if requisition.status != "approved":
                raise RequisitionConflict("Only approved requisitions can be published.")
            if not requisition.description.strip():
                raise RequisitionConflict("Add a job description before publishing.")
            if requisition.published_at is None:
                title_slug = re.sub(r"[^a-z0-9]+", "-", requisition.title.casefold()).strip("-")[:100]
                requisition.public_slug = f"{title_slug or 'role'}-{requisition.requisition_id[:8]}"
                requisition.published_at = datetime.now(timezone.utc)
                requisition.updated_at = requisition.published_at
                self._add_event(session, actor_sub, "requisition.published", None, {
                    "requisition_id": requisition_id,
                    "public_slug": requisition.public_slug,
                })
            return self._requisition_dict(requisition)

    def unpublish_requisition(self, requisition_id: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            requisition = session.scalar(select(Requisition).where(
                Requisition.tenant_id == self.organization_id,
                Requisition.requisition_id == requisition_id,
            ).with_for_update())
            if requisition is None:
                return None
            if requisition.published_at is not None:
                requisition.published_at = None
                requisition.updated_at = datetime.now(timezone.utc)
                self._add_event(session, actor_sub, "requisition.unpublished", None, {
                    "requisition_id": requisition_id,
                })
            return self._requisition_dict(requisition)

    def consume_rate_limits(
        self, limits: list[tuple[str, int]], window_seconds: int, now: datetime | None = None,
    ) -> int | None:
        """Count one request against each ``(bucket, limit)``, stopping at the first that is full.

        Returns None when allowed, otherwise the seconds until the window resets.
        The increment is a single atomic upsert, so concurrent API processes
        cannot let extra requests through.
        """
        now = now or datetime.now(timezone.utc)
        elapsed = int(now.timestamp()) % window_seconds
        window_start = now.replace(microsecond=0) - timedelta(seconds=elapsed)
        insert = postgresql_insert if self.engine.dialect.name == "postgresql" else sqlite_insert
        with self._sessions.begin() as session:
            for bucket, limit in limits:
                count = session.scalar(
                    insert(RateLimitCounter)
                    .values(tenant_id=self.organization_id, bucket=bucket, window_start=window_start, count=1)
                    .on_conflict_do_update(
                        index_elements=["tenant_id", "bucket", "window_start"],
                        set_={"count": RateLimitCounter.count + 1},
                    )
                    .returning(RateLimitCounter.count)
                )
                if count == 1:
                    session.execute(delete(RateLimitCounter).where(
                        RateLimitCounter.tenant_id == self.organization_id,
                        RateLimitCounter.window_start < window_start,
                    ).execution_options(synchronize_session=False))
                if count > limit:
                    return window_seconds - elapsed
        return None

    def list_public_jobs(self) -> list[dict[str, Any]]:
        with self._sessions() as session:
            tenant = session.scalar(select(Tenant).where(
                Tenant.tenant_id == self.organization_id,
                Tenant.status == "active",
            ))
            if tenant is None:
                return []
            jobs = session.scalars(select(Requisition).where(
                Requisition.tenant_id == self.organization_id,
                Requisition.status == "approved",
                Requisition.published_at.is_not(None),
            ).order_by(Requisition.published_at.desc())).all()
            return [self._public_job_dict(job, tenant.display_name) for job in jobs]

    def get_public_job(self, public_slug: str) -> dict[str, Any] | None:
        with self._sessions() as session:
            tenant = session.scalar(select(Tenant).where(
                Tenant.tenant_id == self.organization_id,
                Tenant.status == "active",
            ))
            if tenant is None:
                return None
            job = session.scalar(select(Requisition).where(
                Requisition.tenant_id == self.organization_id,
                Requisition.public_slug == public_slug,
                Requisition.status == "approved",
                Requisition.published_at.is_not(None),
            ))
            return self._public_job_dict(job, tenant.display_name) if job else None

    @staticmethod
    def _public_job_dict(requisition: Requisition, organization_name: str) -> dict[str, Any]:
        return {
            "tenant_id": requisition.tenant_id,
            "organization_name": organization_name,
            "requisition_id": requisition.requisition_id,
            "slug": requisition.public_slug,
            "title": requisition.title,
            "description": requisition.description,
            "department": requisition.department,
            "location": requisition.location,
            "employment_type": requisition.employment_type,
            "published_at": requisition.published_at.isoformat() if requisition.published_at else None,
        }

    def publish_workflow(self, key: str, stages: list[dict[str, str]], actor_sub: str,
                         actor_user_id: str,
                         transitions: list[dict[str, str]] | None = None) -> dict[str, Any]:
        with self._sessions.begin() as session:
            version = (session.scalar(select(func.max(WorkflowDefinition.version)).where(
                WorkflowDefinition.tenant_id == self.organization_id,
                WorkflowDefinition.workflow_key == key,
            )) or 0) + 1
            workflow = WorkflowDefinition(
                workflow_id=uuid.uuid4().hex, tenant_id=self.organization_id,
                workflow_key=key, version=version,
                definition={"stages": stages, "transitions": transitions or []},
                status="published", created_at=datetime.now(timezone.utc), created_by=actor_user_id,
            )
            session.add(workflow)
            self._add_event(session, actor_sub, "workflow.published", None, {
                "workflow_id": workflow.workflow_id, "key": key, "version": version,
            })
            return self._workflow_dict(workflow)

    def list_workflows(self) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(WorkflowDefinition).where(
                WorkflowDefinition.tenant_id == self.organization_id,
                WorkflowDefinition.status == "published",
            ).order_by(WorkflowDefinition.workflow_key, WorkflowDefinition.version.desc())).all()
            return [self._workflow_dict(row) for row in rows]

    def publish_automation_rule(
            self, key: str, event: str, condition: dict[str, Any],
            action: dict[str, Any], actor_sub: str, actor_user_id: str,
    ) -> dict[str, Any]:
            with self._sessions.begin() as session:
                version = (session.scalar(select(func.max(AutomationRule.version)).where(
                    AutomationRule.tenant_id == self.organization_id,
                    AutomationRule.rule_key == key,
                )) or 0) + 1
                rule = AutomationRule(
                    rule_id=uuid.uuid4().hex,
                    tenant_id=self.organization_id,
                    rule_key=key,
                    version=version,
                    event=event,
                    condition=condition,
                    action=action,
                    status="active",
                    created_at=datetime.now(timezone.utc),
                    created_by=actor_user_id,
                )
                session.add(rule)
                self._add_event(session, actor_sub, "automation_rule.published", None, {
                    "rule_id": rule.rule_id,
                    "key": key,
                    "version": version,
                })
                return self._automation_rule_dict(rule)

    def list_automation_rules(self) -> list[dict[str, Any]]:
            with self._sessions() as session:
                rows = session.scalars(select(AutomationRule).where(
                    AutomationRule.tenant_id == self.organization_id,
                    AutomationRule.status == "active",
                ).order_by(AutomationRule.rule_key, AutomationRule.version.desc())).all()
                return [self._automation_rule_dict(row) for row in rows]

    @staticmethod
    def _automation_rule_dict(rule: AutomationRule) -> dict[str, Any]:
            return {
                "rule_id": rule.rule_id,
                "key": rule.rule_key,
                "version": rule.version,
                "event": rule.event,
                "condition": rule.condition,
                "action": rule.action,
                "status": rule.status,
                "created_at": rule.created_at.isoformat(),
            }

    @staticmethod
    def _workflow_dict(workflow: WorkflowDefinition) -> dict[str, Any]:
        return {"workflow_id": workflow.workflow_id, "key": workflow.workflow_key,
                "version": workflow.version, "stages": workflow.definition["stages"],
                "transitions": workflow.definition.get("transitions", []),
                "status": workflow.status, "created_at": workflow.created_at.isoformat()}

    def _application_stages(self, session: Session, requisition_id: str) -> list[str]:
        requisition = session.scalar(select(Requisition).where(
            Requisition.tenant_id == self.organization_id,
            Requisition.requisition_id == requisition_id,
        ))
        if requisition and requisition.workflow_id:
            workflow = session.scalar(select(WorkflowDefinition).where(
                WorkflowDefinition.tenant_id == self.organization_id,
                WorkflowDefinition.workflow_id == requisition.workflow_id,
            ))
            if workflow:
                return [stage["key"] for stage in workflow.definition["stages"]]
        return ["new", "screen", "interview", "offer"]

    def create_application(
        self, *, requisition_id: str, application_id: str, candidate_id: str,
        identity_encrypted: str, source: str | None, actor_sub: str,
        identity_key_hash: str | None = None,
        consent_at: datetime | None = None,
        privacy_notice_version: str | None = None,
        document_content_encrypted: str | None = None,
        document_original_encrypted: str | None = None,
        document_skills: list[str] | None = None,
    ) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        if (document_content_encrypted is None) != (document_original_encrypted is None):
            raise ValueError("Both encrypted document payloads must be provided together.")
        with self._sessions.begin() as session:
            requisition = session.scalar(select(Requisition).where(
                Requisition.requisition_id == requisition_id,
                Requisition.tenant_id == self.organization_id,
            ))
            if requisition is None:
                return None
            if requisition.status != "approved":
                raise RequisitionConflict("Applications can only be added to an approved requisition.")
            candidate = None
            if identity_key_hash is not None:
                candidate = session.scalar(select(CandidateRecord).where(
                    CandidateRecord.tenant_id == self.organization_id,
                    CandidateRecord.identity_key_hash == identity_key_hash,
                ).with_for_update())
            if candidate is not None:
                existing_application = session.scalar(select(Application).where(
                    Application.tenant_id == self.organization_id,
                    Application.candidate_id == candidate.candidate_id,
                    Application.requisition_id == requisition_id,
                ))
                if existing_application is not None:
                    self._add_event(session, actor_sub, "application.duplicate_submission", None, {
                        "application_id": existing_application.application_id,
                        "requisition_id": requisition_id,
                    })
                    return {**self._application_dict(existing_application), "duplicate": True}
                if candidate.deleted_at is not None:
                    raise RequisitionConflict("A previously deleted candidate record requires administrator review.")
            else:
                candidate = CandidateRecord(
                    candidate_id=candidate_id,
                    tenant_id=self.organization_id,
                    identity_encrypted=identity_encrypted,
                    identity_key_hash=identity_key_hash,
                    created_at=now,
                )
                session.add(candidate)
                session.flush()
            application = Application(
                application_id=application_id, tenant_id=self.organization_id,
                candidate_id=candidate.candidate_id, requisition_id=requisition_id,
                stage_key=self._application_stages(session, requisition_id)[0], status="active", source=source,
                consent_at=consent_at, privacy_notice_version=privacy_notice_version,
                created_at=now, updated_at=now,
            )
            session.add(application)
            session.flush()
            document_id = None
            if document_content_encrypted is not None and document_original_encrypted is not None:
                document_id = uuid.uuid4().hex
                document = CandidateDocument(
                    document_id=document_id,
                    tenant_id=self.organization_id,
                    candidate_id=candidate.candidate_id,
                    content_encrypted=document_content_encrypted,
                    original_encrypted=document_original_encrypted,
                    created_at=now,
                )
                session.add(document)
                session.flush()
                indexed_skills = set(document_skills or [])
                if document_skills is not None:
                    indexed_skills.add(LITERAL_INDEX_VERSION)
                session.add_all(
                    DocumentSkill(document_id=document_id, tenant_id=self.organization_id, skill=skill)
                    for skill in sorted(indexed_skills)
                )
            self._add_event(session, actor_sub, "application.created", None, {
                "application_id": application_id, "requisition_id": requisition_id,
            })
            result = {**self._application_dict(application), "duplicate": False}
            if document_id is not None:
                result["document_id"] = document_id
                session.add(BackgroundJob(
                    job_id=uuid.uuid4().hex, tenant_id=self.organization_id, dedup_key=f"assess:{application_id}",
                    kind="assess_application", status="queued", available_at=now, attempts=0, created_at=now,
                    payload={"application_id": application_id},
                ))
            return result

    def list_applications(self, requisition_id: str, actor_sub: str) -> list[dict[str, Any]] | None:
        with self._sessions.begin() as session:
            exists = session.scalar(select(Requisition.requisition_id).where(
                Requisition.requisition_id == requisition_id,
                Requisition.tenant_id == self.organization_id,
            ))
            if exists is None:
                return None
            applications = session.scalars(select(Application).where(
                Application.requisition_id == requisition_id,
                Application.tenant_id == self.organization_id,
            ).order_by(Application.created_at.desc())).all()
            self._add_event(session, actor_sub, "application.listed", None, {
                "requisition_id": requisition_id, "count": len(applications),
            })
            return [self._application_dict(item) for item in applications]

    def list_candidates(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.execute(
                select(
                    CandidateRecord,
                    func.count(Application.application_id),
                    func.max(Application.created_at),
                )
                .join(
                    Application,
                    (Application.tenant_id == CandidateRecord.tenant_id)
                    & (Application.candidate_id == CandidateRecord.candidate_id),
                )
                .where(
                    CandidateRecord.tenant_id == self.organization_id,
                    CandidateRecord.deleted_at.is_(None),
                )
                .group_by(CandidateRecord.candidate_id)
                .order_by(func.max(Application.created_at).desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                {
                    "candidate_id": candidate.candidate_id,
                    "created_at": candidate.created_at.isoformat(),
                    "application_count": application_count,
                    "last_applied_at": last_applied_at.isoformat() if last_applied_at else None,
                }
                for candidate, application_count, last_applied_at in rows
            ]

    def get_candidate_profile(self, candidate_id: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            candidate = session.scalar(select(CandidateRecord).where(
                CandidateRecord.tenant_id == self.organization_id,
                CandidateRecord.candidate_id == candidate_id,
                CandidateRecord.deleted_at.is_(None),
            ))
            if candidate is None:
                return None
            applications = session.execute(
                select(Application, Requisition.title)
                .join(
                    Requisition,
                    (Requisition.tenant_id == Application.tenant_id)
                    & (Requisition.requisition_id == Application.requisition_id),
                )
                .where(
                    Application.tenant_id == self.organization_id,
                    Application.candidate_id == candidate_id,
                )
                .order_by(Application.created_at.desc())
            ).all()
            self._add_event(session, actor_sub, "candidate.profile_viewed", None, {
                "candidate_id": candidate_id,
            })
            return {
                "candidate_id": candidate.candidate_id,
                "identity_encrypted": candidate.identity_encrypted,
                "created_at": candidate.created_at.isoformat(),
                "applications": [
                    {**self._application_dict(application), "requisition_title": title}
                    for application, title in applications
                ],
            }

    def export_candidate_data(self, candidate_id: str, actor_sub: str) -> dict[str, Any] | None:
        """Return the tenant-owned applicant data for an authorized export."""
        with self._sessions.begin() as session:
            candidate = session.scalar(select(CandidateRecord).where(
                CandidateRecord.tenant_id == self.organization_id,
                CandidateRecord.candidate_id == candidate_id,
                CandidateRecord.deleted_at.is_(None),
            ))
            if candidate is None:
                return None

            applications = session.execute(
                select(Application, Requisition.title)
                .join(
                    Requisition,
                    (Requisition.tenant_id == Application.tenant_id)
                    & (Requisition.requisition_id == Application.requisition_id),
                )
                .where(
                    Application.tenant_id == self.organization_id,
                    Application.candidate_id == candidate_id,
                )
                .order_by(Application.created_at.desc())
            ).all()

            documents = session.scalars(select(CandidateDocument).where(
                CandidateDocument.tenant_id == self.organization_id,
                CandidateDocument.candidate_id == candidate_id,
            ).order_by(CandidateDocument.created_at.desc())).all()

            interviews = session.scalars(
                select(Interview)
                .join(Application, (Application.tenant_id == Interview.tenant_id)
                      & (Application.application_id == Interview.application_id))
                .where(
                    Interview.tenant_id == self.organization_id,
                    Application.candidate_id == candidate_id,
                )
                .order_by(Interview.starts_at.desc())
            ).all()

            communications = session.scalars(
                select(CandidateCommunication)
                .join(Application, (Application.tenant_id == CandidateCommunication.tenant_id)
                      & (Application.application_id == CandidateCommunication.application_id))
                .where(
                    CandidateCommunication.tenant_id == self.organization_id,
                    Application.candidate_id == candidate_id,
                )
                .order_by(CandidateCommunication.created_at.desc())
            ).all()

            application_ids = [application.application_id for application, _ in applications]
            feedback = {row.interview_id: row for row in session.scalars(select(InterviewFeedback).where(
                InterviewFeedback.tenant_id == self.organization_id,
                InterviewFeedback.interview_id.in_([interview.interview_id for interview in interviews]),
            ))}
            offers = session.scalars(select(Offer).where(
                Offer.tenant_id == self.organization_id, Offer.application_id.in_(application_ids),
            ).order_by(Offer.created_at.desc())).all()
            tasks = session.scalars(select(RecruitingTask).where(
                RecruitingTask.tenant_id == self.organization_id, RecruitingTask.application_id.in_(application_ids),
            ).order_by(RecruitingTask.created_at.desc())).all()
            external_references = session.scalars(select(ExternalApplication).where(
                ExternalApplication.tenant_id == self.organization_id,
                ExternalApplication.application_id.in_(application_ids),
            )).all()

            identity = unprotect_payload(candidate.identity_encrypted)
            assessments = session.scalars(select(ApplicationAssessment).where(
                ApplicationAssessment.tenant_id == self.organization_id,
                ApplicationAssessment.application_id.in_(application_ids),
            )).all()
            certain_runs, possible_runs = self._matching_screening_runs(session, identity)
            screening_runs = [
                {
                    "run_id": run.run_id,
                    "job_title": run.job_title,
                    "created_at": run.created_at.isoformat(),
                    "contact": payload["identities"][key],
                    "redacted_text": payload.get("redacted_documents", {}).get(key),
                    "assessment": payload.get("result", {}).get("details", {}).get(key),
                }
                for run, payload, keys in certain_runs
                for key in keys
            ]
            exported_documents = []
            for document in documents:
                exported_documents.append({
                    "document_id": document.document_id,
                    "text": unprotect_payload(document.content_encrypted),
                    "created_at": document.created_at.isoformat(),
                })

            result = {
                "candidate_id": candidate.candidate_id,
                "identity": identity,
                "created_at": candidate.created_at.isoformat(),
                "applications": [
                    {**self._application_dict(application), "requisition_title": title}
                    for application, title in applications
                ],
                "documents": exported_documents,
                "interviews": [
                    {
                        "interview_id": interview.interview_id,
                        "interviewer": interview.interviewer,
                        "criteria": interview.criteria,
                        "starts_at": interview.starts_at.isoformat(),
                        "ends_at": interview.ends_at.isoformat(),
                        "status": interview.status,
                        "feedback": {
                            "ratings": feedback[interview.interview_id].ratings,
                            "notes": feedback[interview.interview_id].notes,
                            "recorded_at": feedback[interview.interview_id].recorded_at.isoformat(),
                        } if interview.interview_id in feedback else None,
                    }
                    for interview in interviews
                ],
                "communications": [
                    {
                        "communication_id": communication.communication_id,
                        "channel": communication.channel,
                        "subject": communication.subject,
                        "body": unprotect_payload(communication.body_encrypted).get("body"),
                        "status": communication.status,
                        "created_at": communication.created_at.isoformat(),
                        "sent_at": communication.sent_at.isoformat() if communication.sent_at else None,
                    }
                    for communication in communications
                ],
                "offers": [
                    {**self._offer_dict(offer), "terms": unprotect_payload(offer.terms_encrypted).get("terms")}
                    for offer in offers
                ],
                "tasks": [self._task_dict(task) for task in tasks],
                "external_references": [
                    {
                        "provider": reference.provider,
                        "external_id": reference.external_id,
                        "application_id": reference.application_id,
                    }
                    for reference in external_references
                ],
                "assessments": [
                    {"application_id": row.application_id, "score": row.score, "recommendation": row.recommendation,
                     "outcome": row.outcome, "details": unprotect_payload(row.details_encrypted)}
                    for row in assessments
                ],
                "screening_runs": screening_runs,
                # Same name, other contact details: listed for review, since it may be someone else.
                "possible_screening_runs": [
                    {"run_id": run.run_id, "job_title": run.job_title, "created_at": run.created_at.isoformat()}
                    for run, _, _ in possible_runs
                ],
            }
            self._add_event(session, actor_sub, "candidate.exported", None, {
                "candidate_id": candidate_id,
                "application_count": len(applications),
                "document_count": len(documents),
                "screening_run_count": len(screening_runs),
            })
            return result

    def _matching_screening_runs(
        self, session: Session, identity: dict[str, Any], *, lock: bool = False,
    ) -> tuple[list[tuple[ScreeningRun, dict[str, Any], list[str]]], list[tuple[ScreeningRun, dict[str, Any], list[str]]]]:
        """Saved screening runs holding this person's resume: (certain, same name only).

        Runs are not linked to candidate records, so their encrypted payloads
        have to be read. The same email, or the same phone and name, is certain.
        A matching name alone could be someone else, so it is reported separately.
        """
        email = comparable_email(identity.get("email"))
        phone, name = self._comparable_phone(identity.get("phone")), str(identity.get("name") or "")
        certain, possible = [], []
        query = select(ScreeningRun).where(
            ScreeningRun.organization_id == self.organization_id,
            ScreeningRun.expires_at > datetime.now(timezone.utc),
        ).order_by(ScreeningRun.run_id)
        if lock:
            # Wait for a chat that is saving, so it cannot write the erased resume back.
            query = query.with_for_update()
        for run in session.scalars(query.execution_options(yield_per=20)):
            try:
                payload = unprotect_payload(run.payload_encrypted)
            except (RuntimeError, ValueError) as error:
                raise UnreadableScreeningRun(f"Saved screening run {run.run_id} could not be decrypted") from error
            sure, unsure = [], []
            for key, contact in payload.get("identities", {}).items():
                same_name = same_person_name(name, str(contact.get("name") or ""))
                same_phone = bool(phone) and phone == self._comparable_phone(contact.get("phone"))
                if (email and email == comparable_email(contact.get("email"))) or (same_phone and same_name):
                    sure.append(key)
                elif same_name:
                    unsure.append(key)
            if sure:
                certain.append((run, payload, sure))
            if unsure:
                possible.append((run, payload, unsure))
        return certain, possible

    @staticmethod
    def _comparable_phone(value: Any) -> str:
        """The last nine digits, which are the same with and without a country code."""
        digits = re.sub(r"\D", "", str(value or ""))
        return digits[-9:] if len(digits) >= 9 else ""

    def candidate_screening_matches(self, candidate_id: str) -> dict[str, int] | None:
        """How many saved runs an erasure would cover, and how many match by name only."""
        with self._sessions() as session:
            candidate = session.scalar(select(CandidateRecord).where(
                CandidateRecord.tenant_id == self.organization_id,
                CandidateRecord.candidate_id == candidate_id,
                CandidateRecord.deleted_at.is_(None),
            ))
            if candidate is None:
                return None
            certain, possible = self._matching_screening_runs(session, unprotect_payload(candidate.identity_encrypted))
            return {"matching_runs": len(certain), "name_only_runs": len(possible)}

    def _erase_from_screening_runs(
        self, session: Session, identity: dict[str, Any], erase_name_matches: bool | None,
    ) -> int:
        session.execute(delete(ScreeningRun).where(
            ScreeningRun.organization_id == self.organization_id,
            ScreeningRun.expires_at <= datetime.now(timezone.utc),
        ).execution_options(synchronize_session=False))
        certain, possible = self._matching_screening_runs(session, identity, lock=True)
        if possible and erase_name_matches is None:
            raise PossibleScreeningMatches(
                f"{len(possible)} saved screening run(s) contain someone with the same name but different or missing "
                "contact details. Set name_matches to erase or keep."
            )
        found: dict[str, tuple[ScreeningRun, dict[str, Any], set[str]]] = {}
        for run, payload, keys in certain + (possible if erase_name_matches else []):
            found.setdefault(run.run_id, (run, payload, set()))[2].update(keys)
        for run, payload, erased in found.values():
            remaining = {key: text for key, text in payload.get("redacted_documents", {}).items() if key not in erased}
            if not remaining:
                session.delete(run)
                continue
            result = payload.get("result", {})
            payload["redacted_documents"] = remaining
            payload["identities"] = {k: v for k, v in payload["identities"].items() if k not in erased}
            # Saved answers can quote the erased resume.
            payload["conversation"] = []
            result["details"] = {k: v for k, v in result.get("details", {}).items() if k not in erased}
            result["ranking"] = [
                {**row, "rank": rank}
                for rank, row in enumerate(
                    (row for row in result.get("ranking", []) if row.get("candidate") not in erased), 1,
                )
            ]
            run.payload_encrypted = protect_payload(payload)
            run.candidate_count = len(remaining)
        return len(found)

    def delete_candidate_data(
        self, candidate_id: str, actor_sub: str, erase_name_matches: bool | None = None,
    ) -> bool:
        """Erase an applicant's personal data, keeping a de-identified application record.

        The application rows survive without identity so hiring counts stay
        correct, and an external reference stays as a suppression marker so a
        connector cannot silently re-import the erased person. Raises
        PossibleScreeningMatches, changing nothing, when saved runs match by name
        only and ``erase_name_matches`` does not say what to do with them.
        """
        with self._sessions.begin() as session:
            candidate = session.scalar(select(CandidateRecord).where(
                CandidateRecord.tenant_id == self.organization_id,
                CandidateRecord.candidate_id == candidate_id,
                CandidateRecord.deleted_at.is_(None),
            ).with_for_update())
            if candidate is None:
                return False

            now = datetime.now(timezone.utc)
            identity = unprotect_payload(candidate.identity_encrypted)
            erased = {"screening_runs": self._erase_from_screening_runs(session, identity, erase_name_matches)}

            application_ids = select(Application.application_id).where(
                Application.tenant_id == self.organization_id,
                Application.candidate_id == candidate_id,
            )
            interview_ids = select(Interview.interview_id).where(
                Interview.tenant_id == self.organization_id,
                Interview.application_id.in_(application_ids),
            )
            document_ids = select(CandidateDocument.document_id).where(
                CandidateDocument.tenant_id == self.organization_id,
                CandidateDocument.candidate_id == candidate_id,
            )
            # Children first: SQLite does not enforce the cascading foreign keys.
            for name, model, condition in (
                ("interview_feedback", InterviewFeedback, InterviewFeedback.interview_id.in_(interview_ids)),
                ("interviews", Interview, Interview.application_id.in_(application_ids)),
                ("communications", CandidateCommunication, CandidateCommunication.application_id.in_(application_ids)),
                ("offers", Offer, Offer.application_id.in_(application_ids)),
                ("tasks", RecruitingTask, RecruitingTask.application_id.in_(application_ids)),
                ("assessments", ApplicationAssessment, ApplicationAssessment.application_id.in_(application_ids)),
                ("booking_links", BookingLink, BookingLink.application_id.in_(application_ids)),
                ("document_skills", DocumentSkill, DocumentSkill.document_id.in_(document_ids)),
                ("documents", CandidateDocument, CandidateDocument.candidate_id == candidate_id),
            ):
                erased[name] = session.execute(
                    delete(model)
                    .where(model.tenant_id == self.organization_id, condition)
                    .execution_options(synchronize_session=False)
                ).rowcount

            session.execute(
                update(Application)
                .where(
                    Application.tenant_id == self.organization_id,
                    Application.candidate_id == candidate_id,
                    Application.status == "active",
                )
                .values(status="withdrawn", updated_at=now)
            )
            candidate.deleted_at = now
            candidate.identity_encrypted = ""
            candidate.identity_key_hash = None
            self._add_event(session, actor_sub, "candidate.deleted", None, {
                "candidate_id": candidate_id,
                "deleted_at": now.isoformat(),
                "erased": erased,
            })
            return True

    def _application_accepts_records(self, session: Session, application_id: str) -> bool:
        """Whether an application exists and its candidate has not been erased."""
        # The lock makes a concurrent erasure wait, then remove what was just added.
        return session.scalar(
            select(CandidateRecord.candidate_id)
            .join(Application, (Application.tenant_id == CandidateRecord.tenant_id)
                  & (Application.candidate_id == CandidateRecord.candidate_id))
            .where(
                Application.tenant_id == self.organization_id,
                Application.application_id == application_id,
                CandidateRecord.deleted_at.is_(None),
            )
            .with_for_update(of=CandidateRecord)
        ) is not None

    def get_application_identity(self, application_id: str, actor_sub: str) -> str | None:
        with self._sessions.begin() as session:
            application = session.scalar(select(Application).where(
                Application.application_id == application_id,
                Application.tenant_id == self.organization_id,
            ))
            if application is None:
                return None
            candidate = session.scalar(select(CandidateRecord).where(
                CandidateRecord.candidate_id == application.candidate_id,
                CandidateRecord.tenant_id == self.organization_id,
                CandidateRecord.deleted_at.is_(None),
            ))
            if candidate is None:
                return None
            self._add_event(session, actor_sub, "application.identity_revealed", None, {
                "application_id": application_id,
            })
            return candidate.identity_encrypted

    def transition_application(
        self, application_id: str, *, stage_key: str, status: str,
        reason: str | None, actor_sub: str,
    ) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            application = session.scalar(select(Application).where(
                Application.application_id == application_id,
                Application.tenant_id == self.organization_id,
            ))
            if application is None:
                return None
            if application.status != "active":
                raise RequisitionConflict("A closed application cannot be changed.")
            if stage_key not in self._application_stages(session, application.requisition_id):
                raise RequisitionConflict("The stage is not part of this requisition's workflow.")
            requisition = session.scalar(select(Requisition).where(
                Requisition.tenant_id == self.organization_id,
                Requisition.requisition_id == application.requisition_id,
            ))
            if requisition and requisition.workflow_id:
                workflow = session.scalar(select(WorkflowDefinition).where(
                    WorkflowDefinition.tenant_id == self.organization_id,
                    WorkflowDefinition.workflow_id == requisition.workflow_id,
                ))
                if workflow:
                    transitions = workflow.definition.get("transitions", [])
                    if stage_key != application.stage_key and transitions:
                        allowed = {(item["from_key"], item["to_key"]) for item in transitions}
                        if (application.stage_key, stage_key) not in allowed:
                            raise RequisitionConflict(
                                "The application cannot move from this stage to the selected stage."
                            )
                    stage = next((item for item in workflow.definition["stages"]
                                  if item["key"] == stage_key), None)
                    # A workflow with no stage for this outcome is closed wherever the application is.
                    has_outcome = any(item.get("outcome", "active") == status for item in workflow.definition["stages"])
                    if stage and status != "active" and (has_outcome or stage.get("outcome", "active") != "active"):
                        outcome = stage.get("outcome", "active")
                        if outcome == "active" or outcome != status:
                            raise RequisitionConflict(
                                "The application status must match a terminal stage outcome."
                            )
            old_stage, old_status = application.stage_key, application.status
            application.stage_key, application.status = stage_key, status
            application.updated_at = datetime.now(timezone.utc)
            self._add_event(session, actor_sub, "application.stage_changed", None, {
                "application_id": application_id, "from_stage": old_stage,
                "to_stage": stage_key, "from_status": old_status,
                "to_status": status, "reason": reason,
            })
            rules = session.scalars(select(AutomationRule).where(
                AutomationRule.tenant_id == self.organization_id,
                AutomationRule.status == "active",
                AutomationRule.event == "application.stage_changed",
            ))
            now = datetime.now(timezone.utc)
            for rule in rules:
                if rule.condition.get("to_stage") not in {stage_key, "*"}:
                    continue
                action = rule.action
                if action.get("type") != "create_task":
                    continue
                title = str(action.get("title", "Follow up")).strip()[:200]
                if not title:
                    continue
                due_at = now + timedelta(hours=int(action.get("due_in_hours", 24)))
                payload = {
                    "application_id": application_id,
                    "title": title,
                    "due_at": due_at.isoformat(),
                }
                dedup_key = f"automation:{rule.rule_id}:{application_id}"
                existing = session.scalar(select(BackgroundJob.job_id).where(
                    BackgroundJob.tenant_id == self.organization_id,
                    BackgroundJob.dedup_key == dedup_key,
                ))
                if existing is None:
                    session.add(BackgroundJob(
                        job_id=uuid.uuid4().hex,
                        tenant_id=self.organization_id,
                        dedup_key=dedup_key,
                        kind="execute_automation",
                        status="queued",
                        available_at=now,
                        payload=payload,
                        attempts=0,
                        created_at=now,
                    ))
            return self._application_dict(application)

    @staticmethod
    def _application_dict(application: Application) -> dict[str, Any]:
        return {
            "application_id": application.application_id,
            "candidate_id": application.candidate_id,
            "requisition_id": application.requisition_id,
            "stage_key": application.stage_key,
            "status": application.status,
            "source": application.source,
            "consent_at": application.consent_at.isoformat() if application.consent_at else None,
            "privacy_notice_version": application.privacy_notice_version,
            "created_at": application.created_at.isoformat(),
            "updated_at": application.updated_at.isoformat(),
        }

    def add_candidate_document(self, candidate_id: str, content: str, original: str,
                               actor_sub: str, skills: list[str] | None = None) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            candidate = session.scalar(select(CandidateRecord).where(
                CandidateRecord.tenant_id == self.organization_id,
                CandidateRecord.candidate_id == candidate_id, CandidateRecord.deleted_at.is_(None),
            ).with_for_update())
            if candidate is None:
                return None
            document = CandidateDocument(document_id=uuid.uuid4().hex, tenant_id=self.organization_id,
                                         candidate_id=candidate_id, content_encrypted=content,
                                         original_encrypted=original, created_at=datetime.now(timezone.utc))
            session.add(document)
            session.flush()
            indexed_skills = set(skills or [])
            if skills is not None:
                indexed_skills.add(LITERAL_INDEX_VERSION)
            for skill in sorted(indexed_skills):
                session.add(DocumentSkill(document_id=document.document_id, tenant_id=self.organization_id, skill=skill))
            self._add_event(session, actor_sub, "document.added", None,
                            {"document_id": document.document_id, "candidate_id": candidate_id})
            return {"document_id": document.document_id, "candidate_id": candidate_id,
                    "created_at": document.created_at.isoformat()}

    def search_documents_by_skill(self, skill: str, limit: int, offset: int) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(CandidateDocument).join(
                DocumentSkill, DocumentSkill.document_id == CandidateDocument.document_id
            ).where(DocumentSkill.tenant_id == self.organization_id,
                    CandidateDocument.tenant_id == self.organization_id,
                    DocumentSkill.skill == skill)
              .order_by(CandidateDocument.created_at.desc(), CandidateDocument.document_id.desc())
              .limit(limit).offset(offset)).all()
            return [{"document_id": row.document_id, "candidate_id": row.candidate_id,
                     "created_at": row.created_at.isoformat()} for row in rows]

    def backfill_document_skills(self) -> int:
        from .privacy import unprotect_payload
        from .skills import indexed_skill_mentions

        with self._sessions.begin() as session:
            rows = session.scalars(select(CandidateDocument).where(
                CandidateDocument.tenant_id == self.organization_id,
            ).execution_options(yield_per=50))
            count = 0
            for row in rows:
                existing = set(session.scalars(select(DocumentSkill.skill).where(
                    DocumentSkill.document_id == row.document_id, DocumentSkill.tenant_id == self.organization_id,
                )))
                skills = set(indexed_skill_mentions(unprotect_payload(row.content_encrypted)["text"])) | {LITERAL_INDEX_VERSION}
                for skill in skills - existing:
                    session.add(DocumentSkill(document_id=row.document_id, tenant_id=self.organization_id, skill=skill))
                count += 1
            return count

    def candidate_documents(self, candidate_id: str, limit: int, offset: int) -> list[dict[str, Any]]:
        from .privacy import unprotect_payload

        with self._sessions() as session:
            rows = session.scalars(select(CandidateDocument).where(
                CandidateDocument.tenant_id == self.organization_id,
                CandidateDocument.candidate_id == candidate_id,
            ).order_by(CandidateDocument.created_at.desc(), CandidateDocument.document_id.desc())
              .limit(limit).offset(offset)).all()
            results = []
            for row in rows:
                payload = unprotect_payload(row.content_encrypted)
                results.append({
                    "document_id": row.document_id,
                    "candidate_id": row.candidate_id,
                    "created_at": row.created_at.isoformat(),
                    "filename": payload["filename"],
                    "structured": payload.get("structured"),
                })
            return results

    def document_extraction(self, document_id: str) -> dict[str, Any] | None:
        from .privacy import unprotect_payload

        with self._sessions() as session:
            row = session.scalar(select(CandidateDocument).where(
                CandidateDocument.tenant_id == self.organization_id,
                CandidateDocument.document_id == document_id,
            ))
            if row is None:
                return None
            payload = unprotect_payload(row.content_encrypted)
            if payload.get("structured") is None:
                from .document_processing import extract_document
                payload["structured"] = extract_document(payload["text"])
            return {
                "document_id": row.document_id,
                "filename": payload["filename"],
                "created_at": row.created_at.isoformat(),
                "structured": payload["structured"],
            }

    def review_document_extraction(
        self, document_id: str, correction: dict[str, Any], actor_sub: str,
    ) -> dict[str, Any] | None:
        from .privacy import protect_payload, unprotect_payload

        with self._sessions.begin() as session:
            row = session.scalar(select(CandidateDocument).where(
                CandidateDocument.tenant_id == self.organization_id,
                CandidateDocument.document_id == document_id,
            ))
            if row is None:
                return None
            payload = unprotect_payload(row.content_encrypted)
            structured = payload.get("structured") or {}
            structured.update({
                "skills": correction["skills"],
                "years_experience": correction["years_experience"],
                "education": correction["education"],
                "experience": correction["experience"],
                "review_status": "reviewed",
                "review": {
                    "reviewed_by": actor_sub,
                    "reviewed_at": datetime.now(timezone.utc).isoformat(),
                    "note": correction.get("note"),
                },
            })
            payload["structured"] = structured
            row.content_encrypted = protect_payload(payload)
            self._add_event(session, actor_sub, "document.extraction_reviewed", None, {
                "document_id": document_id,
                "candidate_id": row.candidate_id,
            })
            return {
                "document_id": row.document_id,
                "filename": payload["filename"],
                "created_at": row.created_at.isoformat(),
                "structured": structured,
            }

    def search_candidate_documents(self, candidate_id: str, query: str, limit: int) -> list[dict[str, Any]]:
        from .privacy import unprotect_payload
        from .skills import TAXONOMY

        results = []
        with self._sessions() as session:
            statement = select(CandidateDocument).where(
                CandidateDocument.tenant_id == self.organization_id,
                CandidateDocument.candidate_id == candidate_id,
            )
            canonical = next((name for name in TAXONOMY if name.casefold() == query.casefold()), None)
            if canonical:
                indexed = select(DocumentSkill.document_id).where(
                    DocumentSkill.tenant_id == self.organization_id,
                    DocumentSkill.document_id == CandidateDocument.document_id,
                )
                matching = indexed.where(DocumentSkill.skill == canonical)
                versioned = indexed.where(DocumentSkill.skill == LITERAL_INDEX_VERSION)
                # Include older documents until their literal index is backfilled.
                statement = statement.where(matching.exists() | ~versioned.exists())
            rows = session.scalars(statement.order_by(CandidateDocument.created_at.desc(),
                                                       CandidateDocument.document_id.desc())
                                   .execution_options(yield_per=50))
            for row in rows:
                payload = unprotect_payload(row.content_encrypted)
                position = payload["text"].casefold().find(query.casefold())
                if position >= 0:
                    results.append({"document_id": row.document_id, "filename": payload["filename"],
                                    "created_at": row.created_at.isoformat(),
                                    "excerpt": payload["text"][max(0, position - 100):position + len(query) + 200]})
                    if len(results) >= limit:
                        break
        return results

    def document_original(self, document_id: str, actor_sub: str) -> str | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(CandidateDocument).where(
                CandidateDocument.tenant_id == self.organization_id,
                CandidateDocument.document_id == document_id,
            ))
            if row is None:
                return None
            self._add_event(session, actor_sub, "document.downloaded", None, {"document_id": document_id})
            return row.original_encrypted

    def schedule_interview(self, application_id: str, interviewer: str, starts_at: datetime,
                           ends_at: datetime, criteria: list[str], actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            if not self._application_accepts_records(session, application_id):
                return None
            application = session.scalar(select(Application).where(
                Application.tenant_id == self.organization_id, Application.application_id == application_id,
            ))
            if application.status != "active":
                raise RequisitionConflict("Only active applications can be scheduled.")
            overlap = session.scalar(select(Interview.interview_id).where(
                Interview.tenant_id == self.organization_id, Interview.status == "scheduled",
                Interview.starts_at < ends_at, Interview.ends_at > starts_at,
                (Interview.interviewer == interviewer) | (Interview.application_id == application_id),
            ))
            if overlap:
                raise RequisitionConflict("The interviewer or application already has an overlapping interview.")
            interview = Interview(interview_id=uuid.uuid4().hex, tenant_id=self.organization_id,
                                  application_id=application_id, interviewer=interviewer, starts_at=starts_at,
                                  ends_at=ends_at, criteria=criteria, status="scheduled", created_at=datetime.now(timezone.utc))
            session.add(interview)
            self._add_event(session, actor_sub, "interview.scheduled", None, {"interview_id": interview.interview_id})
            return self._interview_dict(interview)

    def list_interviews(self, application_id: str) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(Interview).where(Interview.tenant_id == self.organization_id,
                Interview.application_id == application_id).order_by(Interview.starts_at)).all()
            return [self._interview_dict(row) for row in rows]

    def get_interview(self, interview_id: str) -> dict[str, Any] | None:
        with self._sessions() as session:
            row = session.scalar(select(Interview).where(Interview.tenant_id == self.organization_id,
                                                         Interview.interview_id == interview_id))
            return self._interview_dict(row) if row else None

    def cancel_interview(self, interview_id: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(Interview).where(Interview.tenant_id == self.organization_id,
                                                         Interview.interview_id == interview_id))
            if row is None:
                return None
            if row.status != "scheduled":
                raise RequisitionConflict("Only scheduled interviews can be cancelled.")
            row.status = "cancelled"
            self._add_event(session, actor_sub, "interview.cancelled", None, {"interview_id": interview_id})
            return self._interview_dict(row)

    def reschedule_interview(self, interview_id: str, starts_at: datetime, ends_at: datetime,
                             actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(Interview).where(
                Interview.tenant_id == self.organization_id,
                Interview.interview_id == interview_id,
            ))
            if row is None:
                return None
            if row.status != "scheduled":
                raise RequisitionConflict("Only scheduled interviews can be rescheduled.")
            overlap = session.scalar(select(Interview.interview_id).where(
                Interview.tenant_id == self.organization_id,
                Interview.status == "scheduled",
                Interview.interview_id != interview_id,
                Interview.starts_at < ends_at,
                Interview.ends_at > starts_at,
                (Interview.interviewer == row.interviewer) | (Interview.application_id == row.application_id),
            ))
            if overlap:
                raise RequisitionConflict("The interviewer or application already has an overlapping interview.")
            row.starts_at = starts_at
            row.ends_at = ends_at
            self._add_event(session, actor_sub, "interview.rescheduled", None, {"interview_id": interview_id})
            return self._interview_dict(row)

    def record_interview_feedback(self, interview_id: str, ratings: dict[str, int], notes: str,
                                  actor_sub: str, recommendation: str | None = None) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(Interview).where(Interview.tenant_id == self.organization_id,
                                                         Interview.interview_id == interview_id).with_for_update())
            if row is None:
                return None
            if row.status != "scheduled":
                raise RequisitionConflict("Feedback is already recorded or the interview was cancelled.")
            if set(ratings) != set(row.criteria):
                raise RequisitionConflict("Ratings must cover the interview's planned criteria.")
            feedback = InterviewFeedback(interview_id=interview_id, tenant_id=self.organization_id,
                                         ratings=ratings, notes=notes, recorded_by=actor_sub,
                                         recommendation=recommendation,
                                         recorded_at=datetime.now(timezone.utc))
            session.add(feedback)
            row.status = "completed"
            self._add_event(session, actor_sub, "interview.feedback_recorded", None, {
                "interview_id": interview_id, "application_id": row.application_id})
            return {"interview_id": interview_id, "ratings": ratings, "notes": notes,
                    "recorded_at": feedback.recorded_at.isoformat()}

    def interview_feedback(self, interview_id: str) -> dict[str, Any] | None:
        with self._sessions() as session:
            row = session.scalar(select(InterviewFeedback).where(
                InterviewFeedback.tenant_id == self.organization_id, InterviewFeedback.interview_id == interview_id,
            ))
            if row is None:
                return None
            return {"interview_id": row.interview_id, "ratings": row.ratings, "notes": row.notes,
                    "recommendation": row.recommendation,
                    "recorded_by": row.recorded_by, "recorded_at": row.recorded_at.isoformat()}

    @staticmethod
    def _interview_dict(row: Interview) -> dict[str, Any]:
        return {"interview_id": row.interview_id, "application_id": row.application_id,
                "interviewer": row.interviewer, "criteria": row.criteria, "starts_at": row.starts_at.isoformat(),
                "ends_at": row.ends_at.isoformat(), "status": row.status}

    def create_task(self, application_id: str, title: str, due_at: datetime, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            if not self._application_accepts_records(session, application_id):
                return None
            row = RecruitingTask(task_id=uuid.uuid4().hex, tenant_id=self.organization_id,
                                 application_id=application_id, title=title, due_at=due_at,
                                 status="open", created_at=datetime.now(timezone.utc))
            session.add(row)
            self._enqueue_task_reminder(session, row)
            self._add_event(session, actor_sub, "task.created", None, {"task_id": row.task_id})
            return self._task_dict(row)

    def _enqueue_task_reminder(self, session: Session, task: RecruitingTask) -> None:
        session.add(BackgroundJob(job_id=uuid.uuid4().hex, tenant_id=self.organization_id,
            dedup_key=f"task-reminder:{task.task_id}", kind="mark_due_tasks", status="queued",
            available_at=task.due_at, attempts=0, created_at=datetime.now(timezone.utc)))

    def tenants_with_work(self) -> list[str]:
        """Every active organization with a job due, so new customers need no worker setup."""
        with self._sessions() as session:
            if self.engine.dialect.name == "postgresql":
                return list(session.scalars(text("SELECT * FROM public.tenants_with_due_jobs()")))
            now = datetime.now(timezone.utc)
            return list(session.scalars(select(BackgroundJob.tenant_id).distinct().join(
                Tenant, Tenant.tenant_id == BackgroundJob.tenant_id).where(
                Tenant.status == "active",
                ((BackgroundJob.status == "queued") & (BackgroundJob.available_at <= now))
                | ((BackgroundJob.status == "running") & (BackgroundJob.lease_until <= now)))))

    def oldest_due_job_seconds(self) -> float:
        """How long the most overdue job has waited, for health checks. Zero when nothing is late."""
        with self._sessions() as session:
            if self.engine.dialect.name == "postgresql":
                return float(session.scalar(text("SELECT public.oldest_due_job_seconds()")))
            now = datetime.now(timezone.utc)
            rows = session.execute(select(BackgroundJob.status, BackgroundJob.available_at, BackgroundJob.lease_until).join(
                Tenant, Tenant.tenant_id == BackgroundJob.tenant_id).where(
                Tenant.status == "active",
                ((BackgroundJob.status == "queued") & (BackgroundJob.available_at <= now))
                | ((BackgroundJob.status == "running") & (BackgroundJob.lease_until <= now)))).all()
            due = [(available if status == "queued" else lease).replace(tzinfo=timezone.utc) for status, available, lease in rows]
            return max(((now - value).total_seconds() for value in due), default=0.0)

    def claim_job(self) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            statement = select(BackgroundJob).where(BackgroundJob.tenant_id == self.organization_id,
                ((BackgroundJob.status == "queued") & (BackgroundJob.available_at <= now)) |
                ((BackgroundJob.status == "running") & (BackgroundJob.lease_until <= now)))
            row = session.scalar(statement.order_by(BackgroundJob.available_at).with_for_update(skip_locked=True).limit(1))
            if row is None:
                return None
            if row.attempts >= MAX_ATTEMPTS:
                row.status, row.lease_until = "failed", None
                return None
            row.status, row.lease_until = "running", now + timedelta(minutes=5)
            row.attempts += 1
            return {
                "job_id": row.job_id,
                "kind": row.kind,
                "attempt": row.attempts,
                "payload": row.payload,
            }

    def finish_job(self, job_id: str, attempt: int, success: bool, error: str | None = None) -> None:
        with self._sessions.begin() as session:
            statement = select(BackgroundJob).where(BackgroundJob.tenant_id == self.organization_id,
                BackgroundJob.job_id == job_id, BackgroundJob.status == "running", BackgroundJob.attempts == attempt)
            row = session.scalar(statement.with_for_update())
            if row is None:
                return
            row.lease_until = None
            if success:
                row.status = "completed"
                row.last_error = None
            elif row.attempts >= MAX_ATTEMPTS:
                row.status = "failed"
                row.last_error = (error or "Job failed after maximum attempts.")[:4000]
            else:
                row.status = "queued"
                row.last_error = (error or "Job failed.")[:4000]
                row.available_at = datetime.now(timezone.utc) + timedelta(seconds=30 * 2 ** (row.attempts - 1))

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(BackgroundJob).where(BackgroundJob.tenant_id == self.organization_id)
                .order_by(BackgroundJob.created_at.desc()).limit(limit)).all()
            return [{"job_id": row.job_id, "kind": row.kind, "status": row.status, "attempts": row.attempts,
                     "available_at": row.available_at.isoformat(), "last_error": row.last_error} for row in rows]

    def retry_job(self, job_id: str, actor_sub: str) -> bool:
        with self._sessions.begin() as session:
            row = session.scalar(select(BackgroundJob).where(BackgroundJob.tenant_id == self.organization_id,
                BackgroundJob.job_id == job_id, BackgroundJob.status == "failed").with_for_update())
            if row is None:
                return False
            row.status, row.attempts, row.lease_until, row.last_error = "queued", 0, None, None
            row.available_at = datetime.now(timezone.utc)
            self._add_event(session, actor_sub, "job.retried", None, {"job_id": job_id})
            return True

    def monthly_usage(self, start: datetime, end: datetime) -> dict[str, int]:
        with self._sessions() as session:
            counts = {}
            for name, model in (("applications", Application), ("documents", CandidateDocument),
                                ("interviews", Interview), ("offers", Offer)):
                counts[name] = session.scalar(select(func.count()).select_from(model).where(
                    model.tenant_id == self.organization_id, model.created_at >= start, model.created_at < end)) or 0
            return counts

    def operational_analytics(self, start: datetime, end: datetime) -> dict[str, Any]:
        with self._sessions() as session:
            requisition_statuses = dict(session.execute(
                select(Requisition.status, func.count()).where(
                    Requisition.tenant_id == self.organization_id,
                    Requisition.created_at >= start,
                    Requisition.created_at < end,
                ).group_by(Requisition.status)
            ).all())
            application_statuses = dict(session.execute(
                select(Application.status, func.count()).where(
                    Application.tenant_id == self.organization_id,
                    Application.created_at >= start,
                    Application.created_at < end,
                ).group_by(Application.status)
            ).all())
            application_stages = dict(session.execute(
                select(Application.stage_key, func.count()).where(
                    Application.tenant_id == self.organization_id,
                    Application.created_at >= start,
                    Application.created_at < end,
                ).group_by(Application.stage_key)
            ).all())
            interview_statuses = dict(session.execute(
                select(Interview.status, func.count()).where(
                    Interview.tenant_id == self.organization_id,
                    Interview.created_at >= start,
                    Interview.created_at < end,
                ).group_by(Interview.status)
            ).all())
            offer_statuses = dict(session.execute(
                select(Offer.status, func.count()).where(
                    Offer.tenant_id == self.organization_id,
                    Offer.created_at >= start,
                    Offer.created_at < end,
                ).group_by(Offer.status)
            ).all())
            job_statuses = dict(session.execute(
                select(BackgroundJob.status, func.count()).where(
                    BackgroundJob.tenant_id == self.organization_id,
                    BackgroundJob.created_at >= start,
                    BackgroundJob.created_at < end,
                ).group_by(BackgroundJob.status)
            ).all())
            open_feedback = session.scalar(
                select(func.count()).select_from(PilotFeedback).where(
                    PilotFeedback.tenant_id == self.organization_id,
                    PilotFeedback.status != "resolved",
                )
            ) or 0
            audit_events = session.scalar(
                select(func.count()).select_from(AuditEvent).where(
                    AuditEvent.organization_id == self.organization_id,
                    AuditEvent.occurred_at >= start,
                    AuditEvent.occurred_at < end,
                )
            ) or 0
            return {
                "requisitions": requisition_statuses,
                "applications": {"status": application_statuses, "stages": application_stages},
                "interviews": interview_statuses,
                "offers": offer_statuses,
                "jobs": job_statuses,
                "open_feedback": open_feedback,
                "audit_events": audit_events,
            }

    def add_pilot_feedback(self, category: str, priority: str, description: str, actor_sub: str) -> dict[str, Any]:
        with self._sessions.begin() as session:
            row = PilotFeedback(feedback_id=uuid.uuid4().hex, tenant_id=self.organization_id,
                category=category, priority=priority, description=description, status="open",
                submitted_by=actor_sub, created_at=datetime.now(timezone.utc))
            session.add(row)
            self._add_event(session, actor_sub, "pilot.feedback_submitted", None, {"feedback_id": row.feedback_id})
            return self._pilot_feedback_dict(row)

    def list_pilot_feedback(self, limit: int) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(PilotFeedback).where(PilotFeedback.tenant_id == self.organization_id)
                .order_by(PilotFeedback.created_at.desc()).limit(limit)).all()
            return [self._pilot_feedback_dict(row) for row in rows]

    def update_pilot_feedback(self, feedback_id: str, status: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(PilotFeedback).where(PilotFeedback.tenant_id == self.organization_id,
                PilotFeedback.feedback_id == feedback_id).with_for_update())
            if row is None:
                return None
            row.status = status
            self._add_event(session, actor_sub, "pilot.feedback_updated", None, {"feedback_id": feedback_id, "status": status})
            return self._pilot_feedback_dict(row)

    @staticmethod
    def _pilot_feedback_dict(row: PilotFeedback) -> dict[str, Any]:
        return {"feedback_id": row.feedback_id, "category": row.category, "priority": row.priority,
                "description": row.description, "status": row.status, "created_at": row.created_at.isoformat()}

    def import_application(self, provider: str, external_id: str, requisition_id: str,
                           identity: str, actor_sub: str,
                           identity_key_hash: str | None = None) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            reference = session.get(ExternalApplication, (self.organization_id, provider, external_id))
            if reference:
                application = session.scalar(select(Application).where(Application.tenant_id == self.organization_id,
                    Application.application_id == reference.application_id))
                if application and application.requisition_id != requisition_id:
                    raise RequisitionConflict("This external reference belongs to another requisition.")
                return self._application_dict(application) if application else None
            requisition = session.scalar(select(Requisition).where(Requisition.tenant_id == self.organization_id,
                                                                  Requisition.requisition_id == requisition_id))
            if requisition is None:
                return None
            if requisition.status != "approved":
                raise RequisitionConflict("Applications require an approved requisition.")
            now = datetime.now(timezone.utc)
            candidate = None
            if identity_key_hash is not None:
                candidate = session.scalar(select(CandidateRecord).where(
                    CandidateRecord.tenant_id == self.organization_id,
                    CandidateRecord.identity_key_hash == identity_key_hash,
                ).with_for_update())
            if candidate is not None and candidate.deleted_at is not None:
                raise RequisitionConflict("A previously deleted candidate record requires administrator review.")
            if candidate is None:
                candidate = CandidateRecord(
                    candidate_id=uuid.uuid4().hex,
                    tenant_id=self.organization_id,
                    identity_encrypted=identity,
                    identity_key_hash=identity_key_hash,
                    created_at=now,
                )
                session.add(candidate)
                session.flush()
            application = session.scalar(select(Application).where(
                Application.tenant_id == self.organization_id,
                Application.candidate_id == candidate.candidate_id,
                Application.requisition_id == requisition_id,
            ))
            duplicate = application is not None
            if application is None:
                application = Application(application_id=uuid.uuid4().hex, tenant_id=self.organization_id,
                    candidate_id=candidate.candidate_id, requisition_id=requisition_id,
                    stage_key=self._application_stages(session, requisition_id)[0], status="active",
                    source=provider, created_at=now, updated_at=now)
                session.add(application)
                session.flush()
            session.add(ExternalApplication(tenant_id=self.organization_id, provider=provider,
                external_id=external_id, application_id=application.application_id))
            self._add_event(session, actor_sub, "application.imported", None,
                            {"application_id": application.application_id, "provider": provider})
            return {**self._application_dict(application), "duplicate": duplicate}

    def create_connector(self, provider: str, kind: str, external_account: str,
                         actor_sub: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            existing = session.scalar(select(IntegrationConnector).where(
                IntegrationConnector.tenant_id == self.organization_id,
                IntegrationConnector.provider == provider,
                IntegrationConnector.external_account == external_account,
            ))
            if existing is not None:
                if existing.status == "disabled":
                    existing.status = "active"
                    existing.kind = kind
                    existing.updated_at = now
                self._add_event(session, actor_sub, "integration.connector_reactivated" if existing.status == "active"
                                else "integration.connector_updated", None, {"connector_id": existing.connector_id})
                return self._connector_dict(existing)
            row = IntegrationConnector(
                connector_id=uuid.uuid4().hex,
                tenant_id=self.organization_id,
                provider=provider,
                kind=kind,
                external_account=external_account,
                status="active",
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            self._add_event(session, actor_sub, "integration.connector_created", None,
                            {"connector_id": row.connector_id, "provider": provider, "kind": kind})
            return self._connector_dict(row)

    def list_connectors(self) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(IntegrationConnector).where(
                IntegrationConnector.tenant_id == self.organization_id,
            ).order_by(IntegrationConnector.created_at.desc())).all()
            return [self._connector_dict(row) for row in rows]

    def disable_connector(self, connector_id: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(IntegrationConnector).where(
                IntegrationConnector.tenant_id == self.organization_id,
                IntegrationConnector.connector_id == connector_id,
            ))
            if row is None:
                return None
            row.status = "disabled"
            row.updated_at = datetime.now(timezone.utc)
            self._add_event(session, actor_sub, "integration.connector_disabled", None,
                            {"connector_id": connector_id})
            return self._connector_dict(row)

    def run_connector_sync(self, connector_id: str, actor_sub: str) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            connector = session.scalar(select(IntegrationConnector).where(
                IntegrationConnector.tenant_id == self.organization_id,
                IntegrationConnector.connector_id == connector_id,
            ))
            if connector is None:
                return None
            run = IntegrationSyncRun(
                run_id=uuid.uuid4().hex,
                tenant_id=self.organization_id,
                connector_id=connector_id,
                status="running",
                reconciled_count=0,
                imported_count=0,
                exported_count=0,
                started_at=now,
            )
            session.add(run)
            session.flush()
            if connector.status != "active":
                run.status = "failed"
                run.error = "Connector is not active."
                run.completed_at = datetime.now(timezone.utc)
                connector.last_error = run.error
                connector.updated_at = run.completed_at
            else:
                references = session.scalars(select(ExternalApplication).where(
                    ExternalApplication.tenant_id == self.organization_id,
                    ExternalApplication.provider == connector.provider,
                )).all()
                application_ids = {reference.application_id for reference in references}
                reconciled = len(application_ids)
                exported_query = select(func.count(Application.application_id)).where(
                    Application.tenant_id == self.organization_id,
                )
                if connector.last_sync_at:
                    exported_query = exported_query.where(Application.updated_at >= connector.last_sync_at)
                exported = session.scalar(exported_query) or 0
                run.reconciled_count = reconciled
                run.exported_count = int(exported)
                run.status = "completed"
                run.completed_at = datetime.now(timezone.utc)
                connector.sync_cursor = run.completed_at.isoformat()
                connector.last_sync_at = run.completed_at
                connector.last_error = None
                connector.updated_at = run.completed_at
            self._add_event(session, actor_sub, "integration.sync_completed" if run.status == "completed"
                            else "integration.sync_failed", None,
                            {"connector_id": connector_id, "run_id": run.run_id, "status": run.status})
            return self._sync_run_dict(run)

    def list_connector_syncs(self, connector_id: str) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(IntegrationSyncRun).where(
                IntegrationSyncRun.tenant_id == self.organization_id,
                IntegrationSyncRun.connector_id == connector_id,
            ).order_by(IntegrationSyncRun.started_at.desc())).all()
            return [self._sync_run_dict(row) for row in rows]

    @staticmethod
    def _connector_dict(row: IntegrationConnector) -> dict[str, Any]:
        return {
            "connector_id": row.connector_id,
            "provider": row.provider,
            "kind": row.kind,
            "external_account": row.external_account,
            "status": row.status,
            "sync_cursor": row.sync_cursor,
            "last_sync_at": row.last_sync_at.isoformat() if row.last_sync_at else None,
            "last_error": row.last_error,
            "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat(),
        }

    @staticmethod
    def _sync_run_dict(row: IntegrationSyncRun) -> dict[str, Any]:
        return {
            "run_id": row.run_id,
            "connector_id": row.connector_id,
            "status": row.status,
            "reconciled_count": row.reconciled_count,
            "imported_count": row.imported_count,
            "exported_count": row.exported_count,
            "error": row.error,
            "started_at": row.started_at.isoformat(),
            "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        }

    def billing_summary(self) -> dict[str, Any]:
        with self._sessions() as session:
            account = session.get(BillingAccount, self.organization_id)
            invoices = session.scalars(select(BillingInvoice).where(
                BillingInvoice.tenant_id == self.organization_id,
            ).order_by(BillingInvoice.created_at.desc()).limit(50)).all()
            return {
                "subscription": self._billing_account_dict(account) if account else None,
                "invoices": [self._billing_invoice_dict(invoice) for invoice in invoices],
            }

    @staticmethod
    def _as_utc(value: datetime | None) -> datetime | None:
        return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value

    @classmethod
    def _subscription_event_applies(
        cls, account: BillingAccount, event_type: str, event_object: dict[str, Any],
        event_at: datetime, last_event: datetime | None,
    ) -> bool:
        ended = {"canceled", "incomplete_expired"}
        if last_event and (event_at < last_event or (event_at == last_event and event_type.endswith(".created"))):
            return False
        current = account.stripe_subscription_id
        if current is None:
            return True
        if cls._stripe_object_id(event_object.get("id")) == current:
            return account.subscription_status not in ended  # Stripe never revives an ended subscription
        # Another subscription: its end is irrelevant, and a completed checkout names the one to follow.
        return event_object.get("status") not in ended and account.subscription_status != "pending"

    def apply_stripe_event(self, event_id: str, event_type: str, event_object: dict[str, Any],
                           tenant_id: str, created: int | None = None) -> bool:
        """Apply a webhook once. Stripe does not guarantee order, so older events change nothing."""
        now = datetime.now(timezone.utc)
        event_at = self._stripe_timestamp(created) or now
        with self._sessions.begin() as session:
            if session.get(StripeWebhookEvent, (tenant_id, event_id)) is not None:
                return False
            account = session.get(BillingAccount, tenant_id, with_for_update=True)
            if account is None:
                account = BillingAccount(tenant_id=tenant_id, updated_at=now, cancel_at_period_end=False)
                session.add(account)
                session.flush()

            last_event = self._as_utc(account.subscription_event_at)
            current_subscription = account.stripe_subscription_id
            if event_type == "checkout.session.completed":
                subscription_id = self._stripe_object_id(event_object.get("subscription"))
                account.stripe_customer_id = self._stripe_object_id(event_object.get("customer")) or account.stripe_customer_id
                if subscription_id and subscription_id != current_subscription and not (last_event and event_at < last_event):
                    account.stripe_subscription_id = subscription_id
                    account.stripe_price_id = event_object.get("metadata", {}).get("price_id")
                    account.subscription_status = "pending"
                    # The subscription's own events can be slightly older than its checkout.
                    account.subscription_event_at = None
            elif event_type.startswith("customer.subscription.") and self._subscription_event_applies(
                account, event_type, event_object, event_at, last_event,
            ):
                account.stripe_customer_id = self._stripe_object_id(event_object.get("customer")) or account.stripe_customer_id
                account.stripe_subscription_id = self._stripe_object_id(event_object.get("id"))
                account.subscription_status = str(event_object.get("status", "unknown"))
                account.subscription_event_at = event_at
                items = event_object.get("items", {}).get("data", [])
                if items:
                    account.stripe_price_id = items[0].get("price", {}).get("id")
                # Newer Stripe API versions report the period on each item.
                period = {**(items[0] if items else {}), **{
                    key: event_object[key] for key in ("current_period_start", "current_period_end")
                    if event_object.get(key) is not None
                }}
                account.current_period_start = self._stripe_timestamp(period.get("current_period_start"))
                account.current_period_end = self._stripe_timestamp(period.get("current_period_end"))
                account.cancel_at_period_end = bool(event_object.get("cancel_at_period_end", False))
            elif event_type.startswith("invoice."):
                invoice_id = self._stripe_object_id(event_object.get("id"))
                if invoice_id:
                    created_at = self._stripe_timestamp(event_object.get("created")) or now
                    paid_timestamp = event_object.get("status_transitions", {}).get("paid_at")
                    invoice = session.get(BillingInvoice, (tenant_id, invoice_id))
                    if invoice is None:
                        invoice = BillingInvoice(
                            tenant_id=tenant_id,
                            stripe_invoice_id=invoice_id,
                            status=str(event_object.get("status", "unknown")),
                            amount_due=int(event_object.get("amount_due") or 0),
                            amount_paid=int(event_object.get("amount_paid") or 0),
                            currency=str(event_object.get("currency") or "usd")[:3],
                            created_at=created_at,
                        )
                        session.add(invoice)
                    status = str(event_object.get("status", "unknown"))
                    # Progress within one second is ordered by how far along the invoice is.
                    order = {"draft": 0, "open": 1, "uncollectible": 2, "paid": 3, "void": 3}
                    last_invoice_event = self._as_utc(invoice.event_at)
                    stale = (invoice.status in {"paid", "void"} and status != invoice.status) or (
                        last_invoice_event is not None
                        and (event_at, order.get(status, 0)) < (last_invoice_event, order.get(invoice.status, 0))
                    )
                    if not stale:
                        invoice.status = status
                        invoice.amount_due = int(event_object.get("amount_due") or 0)
                        invoice.amount_paid = int(event_object.get("amount_paid") or 0)
                        invoice.currency = str(event_object.get("currency") or "usd")[:3]
                        invoice.hosted_invoice_url = event_object.get("hosted_invoice_url")
                        invoice.invoice_pdf = event_object.get("invoice_pdf")
                        invoice.paid_at = self._stripe_timestamp(paid_timestamp)
                        invoice.event_at = event_at

            account.updated_at = now
            session.add(StripeWebhookEvent(
                tenant_id=tenant_id, event_id=event_id, event_type=event_type, received_at=now,
            ))
            self._add_event(session, "system:stripe", f"billing.{event_type}", None, {
                "event_id": event_id,
            })
            return True

    @staticmethod
    def _stripe_object_id(value: Any) -> str | None:
        if isinstance(value, str):
            return value
        if isinstance(value, dict) and isinstance(value.get("id"), str):
            return value["id"]
        return None

    @staticmethod
    def _stripe_timestamp(value: Any) -> datetime | None:
        if not isinstance(value, (int, float)):
            return None
        return datetime.fromtimestamp(value, tz=timezone.utc)

    @staticmethod
    def _billing_account_dict(row: BillingAccount) -> dict[str, Any]:
        return {
            "stripe_customer_id": row.stripe_customer_id,
            "stripe_subscription_id": row.stripe_subscription_id,
            "stripe_price_id": row.stripe_price_id,
            "status": row.subscription_status,
            "current_period_start": row.current_period_start.isoformat() if row.current_period_start else None,
            "current_period_end": row.current_period_end.isoformat() if row.current_period_end else None,
            "cancel_at_period_end": row.cancel_at_period_end,
            "updated_at": row.updated_at.isoformat(),
        }

    @staticmethod
    def _billing_invoice_dict(row: BillingInvoice) -> dict[str, Any]:
        return {
            "invoice_id": row.stripe_invoice_id,
            "status": row.status,
            "amount_due": row.amount_due,
            "amount_paid": row.amount_paid,
            "currency": row.currency,
            "hosted_invoice_url": row.hosted_invoice_url,
            "invoice_pdf": row.invoice_pdf,
            "created_at": row.created_at.isoformat(),
            "paid_at": row.paid_at.isoformat() if row.paid_at else None,
        }

    def export_applications(self, updated_since: datetime, limit: int, offset: int) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(Application).where(Application.tenant_id == self.organization_id,
                Application.updated_at >= updated_since).order_by(Application.updated_at, Application.application_id)
                .limit(limit).offset(offset)).all()
            return [self._application_dict(row) for row in rows]

    def list_tasks(self, application_id: str) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(RecruitingTask).where(RecruitingTask.tenant_id == self.organization_id,
                RecruitingTask.application_id == application_id).order_by(RecruitingTask.due_at)).all()
            return [self._task_dict(row) for row in rows]

    def finish_task(self, task_id: str, status: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(RecruitingTask).where(RecruitingTask.tenant_id == self.organization_id,
                                                               RecruitingTask.task_id == task_id))
            if row is None:
                return None
            if row.status != "open":
                raise RequisitionConflict("Only open tasks can be changed.")
            row.status = status
            self._add_event(session, actor_sub, f"task.{status}", None, {"task_id": task_id})
            return self._task_dict(row)

    def execute_automation(self, payload: dict[str, Any] | None) -> int:
        if not payload:
            raise ValueError("Automation payload is missing.")
        application_id = str(payload.get("application_id", "")).strip()
        title = str(payload.get("title", "")).strip()
        due_at_raw = str(payload.get("due_at", "")).strip()
        if not application_id or not title or not due_at_raw:
            raise ValueError("Automation payload is incomplete.")
        try:
            due_at = datetime.fromisoformat(due_at_raw)
        except ValueError as error:
            raise ValueError("Automation due time is invalid.") from error
        if due_at.tzinfo is None:
            due_at = due_at.replace(tzinfo=timezone.utc)
        with self._sessions.begin() as session:
            application = session.scalar(select(Application).where(
                Application.tenant_id == self.organization_id,
                Application.application_id == application_id,
            ))
            if application is None:
                raise ValueError("Automation application no longer exists.")
            if not self._application_accepts_records(session, application_id):
                return 0  # the candidate was erased after this job was queued
            existing = session.scalar(select(RecruitingTask.task_id).where(
                RecruitingTask.tenant_id == self.organization_id,
                RecruitingTask.application_id == application_id,
                RecruitingTask.title == title,
                RecruitingTask.status == "open",
            ))
            if existing is not None:
                return 0
            task = RecruitingTask(
                task_id=uuid.uuid4().hex,
                tenant_id=self.organization_id,
                application_id=application_id,
                title=title,
                due_at=due_at.astimezone(timezone.utc),
                status="open",
                created_at=datetime.now(timezone.utc),
            )
            session.add(task)
            session.flush()
            self._enqueue_task_reminder(session, task)
            self._add_event(session, "system:automation", "automation.task_created", None, {
                "application_id": application_id,
                "task_id": task.task_id,
            })
            return 1

    def mark_due_tasks(self) -> int:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            rows = session.scalars(select(RecruitingTask).where(RecruitingTask.tenant_id == self.organization_id,
                RecruitingTask.status == "open", RecruitingTask.reminded_at.is_(None), RecruitingTask.due_at <= now)
                .with_for_update(skip_locked=True).limit(100)).all()
            for row in rows:
                row.reminded_at = now
                self._add_event(session, "system:tasks", "task.due", None, {"task_id": row.task_id})
            return len(rows)

    @staticmethod
    def _task_dict(row: RecruitingTask) -> dict[str, Any]:
        return {"task_id": row.task_id, "application_id": row.application_id, "title": row.title,
                "due_at": row.due_at.isoformat(), "status": row.status,
                "reminded_at": row.reminded_at.isoformat() if row.reminded_at else None}

    def create_offer(self, application_id: str, terms: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            if not self._application_accepts_records(session, application_id):
                return None
            application = session.scalar(select(Application).where(Application.tenant_id == self.organization_id,
                                                                   Application.application_id == application_id))
            if application.status != "active":
                raise RequisitionConflict("Offers require an active application.")
            now = datetime.now(timezone.utc)
            row = Offer(offer_id=uuid.uuid4().hex, tenant_id=self.organization_id, application_id=application_id,
                        terms_encrypted=terms, status="draft", created_by=actor_sub, created_at=now, updated_at=now)
            session.add(row)
            self._add_event(session, actor_sub, "offer.created", None, {"offer_id": row.offer_id})
            return self._offer_dict(row)

    def list_offers(self, application_id: str) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(Offer).where(Offer.tenant_id == self.organization_id,
                Offer.application_id == application_id).order_by(Offer.created_at.desc())).all()
            return [self._offer_dict(row) for row in rows]

    def create_communication(self, application_id: str, channel: str, subject: str,
                             body: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            if not self._application_accepts_records(session, application_id):
                return None
            now = datetime.now(timezone.utc)
            row = CandidateCommunication(
                communication_id=uuid.uuid4().hex,
                tenant_id=self.organization_id,
                application_id=application_id,
                channel=channel,
                subject=subject,
                body_encrypted=body,
                status="draft",
                created_by=actor_sub,
                created_at=now,
            )
            session.add(row)
            self._add_event(session, actor_sub, "communication.draft_created", None,
                            {"communication_id": row.communication_id, "channel": channel})
            return self._communication_dict(row)

    def list_communications(self, application_id: str) -> list[dict[str, Any]]:
        with self._sessions() as session:
            rows = session.scalars(select(CandidateCommunication).where(
                CandidateCommunication.tenant_id == self.organization_id,
                CandidateCommunication.application_id == application_id,
            ).order_by(CandidateCommunication.created_at.desc())).all()
            return [self._communication_dict(row) for row in rows]

    def communication_body(self, communication_id: str, actor_sub: str) -> str | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(CandidateCommunication).where(
                CandidateCommunication.tenant_id == self.organization_id,
                CandidateCommunication.communication_id == communication_id,
            ))
            if row is None:
                return None
            self._add_event(session, actor_sub, "communication.body_viewed", None,
                            {"communication_id": communication_id})
            return row.body_encrypted

    @staticmethod
    def _communication_dict(row: CandidateCommunication) -> dict[str, Any]:
        return {
            "communication_id": row.communication_id,
            "application_id": row.application_id,
            "channel": row.channel,
            "subject": row.subject,
            "status": row.status,
            "created_at": row.created_at.isoformat(),
            "sent_at": row.sent_at.isoformat() if row.sent_at else None,
        }

    def offer_terms(self, offer_id: str, actor_sub: str) -> str | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(Offer).where(Offer.tenant_id == self.organization_id, Offer.offer_id == offer_id))
            if row is None:
                return None
            self._add_event(session, actor_sub, "offer.terms_viewed", None, {"offer_id": offer_id})
            return row.terms_encrypted

    def update_offer(self, offer_id: str, status: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            row = session.scalar(select(Offer).where(
                Offer.tenant_id == self.organization_id, Offer.offer_id == offer_id).with_for_update())
            if row is None:
                return None
            allowed = {"draft": {"approved", "withdrawn"}, "approved": {"accepted", "declined", "withdrawn"}}
            if status not in allowed.get(row.status, set()):
                raise RequisitionConflict("This offer transition is not available.")
            row.status, row.updated_at = status, datetime.now(timezone.utc)
            self._add_event(session, actor_sub, f"offer.{status}", None, {
                "offer_id": offer_id, "application_id": row.application_id})
            if status == "accepted":
                task = RecruitingTask(task_id=uuid.uuid4().hex, tenant_id=self.organization_id,
                    application_id=row.application_id, title="Prepare onboarding handoff", due_at=row.updated_at,
                    status="open", created_at=row.updated_at)
                session.add(task)
                self._enqueue_task_reminder(session, task)
            return self._offer_dict(row)

    @staticmethod
    def _offer_dict(row: Offer) -> dict[str, Any]:
        return {"offer_id": row.offer_id, "application_id": row.application_id, "status": row.status,
                "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat()}

    def list_requisitions(self, actor_sub: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._sessions.begin() as session:
            requisitions = session.scalars(
                select(Requisition)
                .where(Requisition.tenant_id == self.organization_id)
                .order_by(Requisition.created_at.desc())
                .limit(max(1, min(limit, 100)))
            ).all()
            self._add_event(session, actor_sub, "requisition.listed", None, {"count": len(requisitions)})
            return [self._requisition_dict(requisition) for requisition in requisitions]

    def get_requisition(self, requisition_id: str, actor_sub: str) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            requisition = session.scalar(
                select(Requisition).where(
                    Requisition.requisition_id == requisition_id,
                    Requisition.tenant_id == self.organization_id,
                )
            )
            if requisition is None:
                return None
            self._add_event(
                session,
                actor_sub,
                "requisition.viewed",
                None,
                {"requisition_id": requisition_id},
            )
            return self._requisition_dict(requisition)

    def submit_requisition_for_approval(
        self,
        *,
        requisition_id: str,
        requester_user_id: str,
        actor_sub: str,
    ) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            requisition = session.scalar(
                select(Requisition)
                .where(
                    Requisition.requisition_id == requisition_id,
                    Requisition.tenant_id == self.organization_id,
                )
                .with_for_update()
            )
            if requisition is None:
                return None
            if requisition.status != "draft":
                raise RequisitionConflict("Only draft requisitions can be submitted for approval.")
            request_number = session.scalar(
                select(func.max(RequisitionApproval.request_number)).where(
                    RequisitionApproval.tenant_id == self.organization_id,
                    RequisitionApproval.requisition_id == requisition_id,
                )
            ) or 0
            approval = RequisitionApproval(
                approval_id=uuid.uuid4().hex,
                tenant_id=self.organization_id,
                requisition_id=requisition_id,
                request_number=request_number + 1,
                status="pending",
                requested_by=requester_user_id,
                requested_at=now,
            )
            requisition.status = "pending_approval"
            requisition.updated_at = now
            session.add(approval)
            session.flush()
            self._add_event(
                session,
                actor_sub,
                "requisition.submitted_for_approval",
                None,
                {"requisition_id": requisition_id, "approval_id": approval.approval_id},
            )
            return self._approval_dict(approval)

    def list_requisition_approvals(self, requisition_id: str, actor_sub: str) -> list[dict[str, Any]] | None:
        with self._sessions.begin() as session:
            requisition_exists = session.scalar(
                select(Requisition.requisition_id).where(
                    Requisition.requisition_id == requisition_id,
                    Requisition.tenant_id == self.organization_id,
                )
            )
            if requisition_exists is None:
                return None
            approvals = session.scalars(
                select(RequisitionApproval)
                .where(
                    RequisitionApproval.tenant_id == self.organization_id,
                    RequisitionApproval.requisition_id == requisition_id,
                )
                .order_by(RequisitionApproval.request_number.desc())
            ).all()
            self._add_event(
                session,
                actor_sub,
                "requisition.approvals_viewed",
                None,
                {"requisition_id": requisition_id},
            )
            return [self._approval_dict(approval) for approval in approvals]

    def decide_requisition_approval(
        self,
        *,
        requisition_id: str,
        approval_id: str,
        approver_user_id: str,
        actor_sub: str,
        decision: str,
        reason: str | None,
    ) -> dict[str, Any] | None:
        if decision not in {"approved", "rejected"}:
            raise ValueError("Decision must be approved or rejected.")
        if decision == "rejected" and not (reason and reason.strip()):
            raise ValueError("A reason is required when rejecting a requisition.")
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            requisition = session.scalar(
                select(Requisition)
                .where(
                    Requisition.requisition_id == requisition_id,
                    Requisition.tenant_id == self.organization_id,
                )
                .with_for_update()
            )
            if requisition is None:
                return None
            approval = session.scalar(
                select(RequisitionApproval)
                .where(
                    RequisitionApproval.approval_id == approval_id,
                    RequisitionApproval.requisition_id == requisition_id,
                    RequisitionApproval.tenant_id == self.organization_id,
                )
                .with_for_update()
            )
            if approval is None:
                return None
            if approval.status != "pending" or requisition.status != "pending_approval":
                raise RequisitionConflict("This approval request is no longer pending.")
            own_request = approver_user_id in {approval.requested_by, requisition.created_by}
            # A second person must approve, unless the organization has nobody else who could.
            if own_request and session.scalar(select(func.count()).select_from(TenantMembership).where(
                TenantMembership.tenant_id == self.organization_id, TenantMembership.role == "admin",
                TenantMembership.status == "active", TenantMembership.user_id != approver_user_id,
            )):
                raise RequisitionSelfApproval("The requester or requisition creator cannot approve it.")

            approval.status = decision
            approval.decided_by = approver_user_id
            approval.decided_at = now
            approval.decision_note = reason.strip() if reason else None
            requisition.status = decision
            requisition.updated_at = now
            self._add_event(
                session,
                actor_sub,
                f"requisition.{decision}",
                None,
                {"requisition_id": requisition_id, "approval_id": approval_id, "sole_administrator": own_request},
            )
            return {
                "approval": self._approval_dict(approval),
                "requisition": self._requisition_dict(requisition),
            }

    @staticmethod
    def _requisition_dict(requisition: Requisition) -> dict[str, Any]:
        return {
            "requisition_id": requisition.requisition_id,
            "title": requisition.title,
            "description": requisition.description,
            "department": requisition.department,
            "location": requisition.location,
            "employment_type": requisition.employment_type,
            "status": requisition.status,
            "public_slug": requisition.public_slug,
            "published_at": requisition.published_at.isoformat() if requisition.published_at else None,
            "workflow_id": requisition.workflow_id,
            "created_by": requisition.created_by,
            "created_at": requisition.created_at.isoformat(),
            "updated_at": requisition.updated_at.isoformat(),
        }

    @staticmethod
    def _approval_dict(approval: RequisitionApproval) -> dict[str, Any]:
        return {
            "approval_id": approval.approval_id,
            "requisition_id": approval.requisition_id,
            "request_number": approval.request_number,
            "status": approval.status,
            "requested_by": approval.requested_by,
            "requested_at": approval.requested_at.isoformat(),
            "decided_by": approval.decided_by,
            "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
            "decision_note": approval.decision_note,
        }

    def check(self) -> None:
        with self._sessions() as session:
            session.execute(select(1))

    def create_run(
        self,
        *,
        run_id: str,
        actor_sub: str,
        job_title: str,
        backend: str,
        blind: bool,
        external_ai: bool,
        candidate_count: int,
        payload_encrypted: str,
        retention_days: int,
    ) -> None:
        self.purge_expired()
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            session.add(
                ScreeningRun(
                    run_id=run_id,
                    organization_id=self.organization_id,
                    created_by=actor_sub,
                    created_at=now,
                    expires_at=now + timedelta(days=retention_days),
                    job_title=job_title,
                    backend=backend,
                    blind=blind,
                    external_ai=external_ai,
                    candidate_count=candidate_count,
                    payload_encrypted=payload_encrypted,
                )
            )
            self._add_event(session, actor_sub, "screening.created", run_id, {"candidate_count": candidate_count})

    def get_run(self, run_id: str, actor_sub: str) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            run = session.scalar(
                select(ScreeningRun).where(
                    ScreeningRun.run_id == run_id,
                    ScreeningRun.organization_id == self.organization_id,
                )
            )
            if run is None:
                return None
            if self._is_expired(run, now):
                session.delete(run)
                self._add_event(session, actor_sub, "screening.expired", run_id, {})
                return None
            self._add_event(session, actor_sub, "screening.viewed", run_id, {})
            return self._run_dict(run)

    def list_runs(self, actor_sub: str, limit: int = 50) -> list[dict[str, Any]]:
        self.purge_expired()
        with self._sessions.begin() as session:
            runs = session.scalars(
                select(ScreeningRun)
                .where(ScreeningRun.organization_id == self.organization_id)
                .order_by(ScreeningRun.created_at.desc())
                .limit(max(1, min(limit, 100)))
            ).all()
            self._add_event(session, actor_sub, "screening.listed", None, {"count": len(runs)})
            return [
                {
                    "run_id": run.run_id,
                    "job_title": run.job_title,
                    "created_at": run.created_at.isoformat(),
                    "candidate_count": run.candidate_count,
                    "backend": run.backend,
                    "expires_at": run.expires_at.isoformat(),
                }
                for run in runs
            ]

    def save_conversation(
        self, run_id: str, actor_sub: str, conversation: list[Any], candidate_ids: set[str],
    ) -> bool:
        """Save a chat, unless a candidate it was based on has since been erased."""
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            run = session.scalar(
                select(ScreeningRun).where(
                    ScreeningRun.run_id == run_id,
                    ScreeningRun.organization_id == self.organization_id,
                ).with_for_update()
            )
            if run is None or self._is_expired(run, now):
                if run is not None:
                    session.delete(run)
                return False
            payload = unprotect_payload(run.payload_encrypted)
            if set(payload.get("redacted_documents", {})) != candidate_ids:
                return False
            payload["conversation"] = conversation
            run.payload_encrypted = protect_payload(payload)
            self._add_event(session, actor_sub, "screening.chat", run_id, {})
            return True

    def record_identity_reveal(self, run_id: str, actor_sub: str) -> bool:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            run = session.scalar(
                select(ScreeningRun).where(
                    ScreeningRun.run_id == run_id,
                    ScreeningRun.organization_id == self.organization_id,
                )
            )
            if run is None or self._is_expired(run, now):
                if run is not None:
                    session.delete(run)
                return False
            self._add_event(session, actor_sub, "identity.revealed", run_id, {})
            return True

    def purge_expired(self, *, all_tenants: bool = False) -> int:
        if all_tenants and self.engine.dialect.name == "postgresql":
            with self._sessions.begin() as session:
                removed = session.scalar(text("SELECT public.purge_expired_screening_runs()"))
                return int(removed or 0)
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            query = select(ScreeningRun).where(ScreeningRun.expires_at <= now)
            if not all_tenants:
                query = query.where(ScreeningRun.organization_id == self.organization_id)
            expired_runs = session.scalars(query).all()
            for run in expired_runs:
                self._add_event(
                    session,
                    "system:retention",
                    "screening.expired",
                    run.run_id,
                    {},
                    organization_id=run.organization_id,
                )
                session.delete(run)
            return len(expired_runs)

    def list_audit_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._sessions() as session:
            events = session.scalars(
                select(AuditEvent)
                .where(AuditEvent.organization_id == self.organization_id)
                .order_by(AuditEvent.occurred_at.desc())
                .limit(max(1, min(limit, 500)))
            ).all()
            return [
                {
                    "event_id": event.event_id,
                    "actor_sub": event.actor_sub,
                    "event_type": event.event_type,
                    "run_id": event.run_id,
                    "occurred_at": event.occurred_at.isoformat(),
                    "details": event.details,
                }
                for event in events
            ]

    @staticmethod
    def _is_expired(run: ScreeningRun, now: datetime) -> bool:
        expires_at = run.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at <= now

    def _add_event(
        self,
        session,
        actor_sub: str,
        event_type: str,
        run_id: str | None,
        details: dict[str, Any],
        *,
        organization_id: str | None = None,
    ) -> None:
        session.add(
            AuditEvent(
                event_id=uuid.uuid4().hex,
                organization_id=organization_id or self.organization_id,
                actor_sub=actor_sub,
                event_type=event_type,
                run_id=run_id,
                occurred_at=datetime.now(timezone.utc),
                details=details,
            )
        )

    @staticmethod
    def _run_dict(run: ScreeningRun) -> dict[str, Any]:
        return {
            "run_id": run.run_id,
            "created_by": run.created_by,
            "created_at": run.created_at.isoformat(),
            "expires_at": run.expires_at.isoformat(),
            "job_title": run.job_title,
            "backend": run.backend,
            "blind": run.blind,
            "external_ai": run.external_ai,
            "candidate_count": run.candidate_count,
            "payload_encrypted": run.payload_encrypted,
        }


def store_from_environment(database_url_variable: str = "DATABASE_URL") -> RunStore:
    url = os.getenv(database_url_variable)
    if not url:
        if database_url_variable != "DATABASE_URL" and os.getenv("RECRUITRAG_ENV", "development").lower() not in {"development", "test"}:
            raise RuntimeError(f"{database_url_variable} must be configured for this production service.")
        url = os.getenv("DATABASE_URL", "sqlite:///./recruitrag-v2.db")
    organization_id = os.getenv("ORGANIZATION_ID", "default")
    return RunStore(url, organization_id)
