"""Organization-scoped FastAPI service for on-demand screening."""

from __future__ import annotations

import base64
import csv
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
import stripe

from . import alerts, autopilot, hire
from .agent import RecruiterAgent
from .auth import Principal, current_principal, validate_auth_configuration
from .document_processing import extract_document
from .health import problems
from .llm import get_llm
from .models import Requirement
from .parsing import MAX_TOTAL_UPLOAD_BYTES, MAX_UPLOAD_BYTES, read_bytes
from .pipeline import ScreeningResult, screen
from .privacy import client_address_hash, identity_key_hash, protect_payload, unprotect_payload
from .rate_limit import WINDOW_SECONDS, client_address, limits_from_environment
from .report import rows
from .settings import validate_public_url
from .skills import TAXONOMY, indexed_skill_mentions
from .storage import (
    PossibleScreeningMatches,
    RequisitionConflict,
    RequisitionSelfApproval,
    RunStore,
    TenantInvitationError,
    TenantMembershipConflict,
    UnreadableScreeningRun,
    store_from_environment,
)

MAX_FILES = 50
MAX_ORGANIZATIONS_PER_PERSON = 5
MAX_JOB_DESCRIPTION_CHARS = 50_000
DEFAULT_RETENTION_DAYS = 90
PUBLIC_APPLICATION_PRIVACY_NOTICE_VERSION = "recruitment-v1"
PUBLIC_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,128}")
logger = logging.getLogger("recruitrag.api")


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=32)
    question: str = Field(min_length=1, max_length=2_000)


class RequisitionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=20_000)
    department: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    employment_type: Literal["full_time", "part_time", "contract", "temporary", "internship"] = "full_time"
    workflow_id: str | None = Field(default=None, min_length=1, max_length=36)


class RequisitionDecision(BaseModel):
    decision: Literal["approved", "rejected"]
    reason: str | None = Field(default=None, max_length=2_000)


class ApplicationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str | None = Field(default=None, max_length=40)
    source: str | None = Field(default=None, max_length=100)


class ApplicationStageChange(BaseModel):
    stage_key: str = Field(min_length=1, max_length=100)
    status: Literal["active", "withdrawn", "hired", "rejected"] = "active"
    reason: str | None = Field(default=None, max_length=2_000)


class WorkflowStage(BaseModel):
    key: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1, max_length=100)
    outcome: Literal["active", "hired", "rejected", "withdrawn"] = "active"


class WorkflowTransition(BaseModel):
    from_key: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")
    to_key: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")


class WorkflowPublish(BaseModel):
    key: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")
    stages: list[WorkflowStage] = Field(min_length=2, max_length=20)
    transitions: list[WorkflowTransition] = Field(default_factory=list, max_length=200)


class DocumentExtractionReview(BaseModel):
    skills: list[str] = Field(default_factory=list, max_length=200)
    years_experience: float = Field(default=0, ge=0, le=80)
    education: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    experience: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    note: str | None = Field(default=None, max_length=2_000)


class InterviewCreate(BaseModel):
    interviewer: str = Field(min_length=1, max_length=200)
    starts_at: datetime
    ends_at: datetime
    criteria: list[str] = Field(min_length=1, max_length=30)


class InterviewReschedule(BaseModel):
    starts_at: datetime
    ends_at: datetime


class FeedbackCreate(BaseModel):
    ratings: dict[str, int] = Field(min_length=1, max_length=30)
    notes: str = Field(min_length=1, max_length=5000)
    recommendation: Literal["yes", "no"] | None = None


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due_at: datetime


class TaskDecision(BaseModel):
    status: Literal["completed", "cancelled"]


class AutomationRuleCreate(BaseModel):
    key: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")
    event: Literal["application.stage_changed"] = "application.stage_changed"
    to_stage: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")
    action: Literal["create_task"] = "create_task"
    title: str = Field(min_length=1, max_length=200)
    due_in_hours: int = Field(default=24, ge=0, le=8760)


class OfferCreate(BaseModel):
    terms: str = Field(min_length=1, max_length=10000)


class OfferOutcome(BaseModel):
    status: Literal["accepted", "declined", "withdrawn"]


class CommunicationCreate(BaseModel):
    channel: Literal["email", "in_app"]
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10000)


class ExternalApplicationCreate(BaseModel):
    provider: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9_-]+$")
    external_id: str = Field(min_length=1, max_length=200)
    requisition_id: str = Field(min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)


class AutopilotUpdate(BaseModel):
    enabled: bool
    advance_score: int = Field(ge=1, le=100)
    decline_score: int = Field(ge=0, le=99)
    interviewer: str = Field(default="", max_length=200)
    timezone: str = Field(default="UTC", max_length=64)
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1, max_length=7)
    start_hour: int = Field(ge=0, le=23)
    end_hour: int = Field(ge=1, le=24)
    duration_minutes: int = Field(ge=15, le=240)
    interviewer_email: str = Field(default="", max_length=320)
    meeting_link: str = Field(default="", max_length=500)


class ApplicationDecision(BaseModel):
    decision: Literal["advance", "decline"]
    reason: str | None = Field(default=None, max_length=1000)


class Scorecard(BaseModel):
    ratings: dict[str, Annotated[int, Field(ge=1, le=5)]] = Field(min_length=1, max_length=20)
    notes: str = Field(min_length=1, max_length=5000)
    recommendation: Literal["yes", "no"]


class OfferSend(BaseModel):
    terms: str = Field(min_length=1, max_length=10000)


class OfferAnswer(BaseModel):
    accept: bool


class InterviewBooking(BaseModel):
    starts_at: datetime


class ConnectorCreate(BaseModel):
    provider: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9_-]+$")
    kind: Literal["ats", "calendar"]
    external_account: str = Field(min_length=1, max_length=200)


class BillingCheckoutCreate(BaseModel):
    price_id: str = Field(min_length=1, max_length=100)
    idempotency_key: str = Field(min_length=16, max_length=255)


class PilotFeedbackCreate(BaseModel):
    category: Literal["bug", "usability", "suggestion"]
    priority: Literal["normal", "high", "blocker"] = "normal"
    description: str = Field(min_length=1, max_length=3000)


class PilotFeedbackUpdate(BaseModel):
    status: Literal["open", "reviewed", "resolved"]


class OrganizationInvitationCreate(BaseModel):
    email: str = Field(min_length=5, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: Literal["admin", "recruiter", "hiring_manager", "interviewer", "viewer"]


class OrganizationMembershipUpdate(BaseModel):
    role: Literal["admin", "recruiter", "hiring_manager", "interviewer", "viewer"] | None = None
    status: Literal["active", "inactive"] | None = None


class OrganizationInvitationAccept(BaseModel):
    token: str = Field(min_length=40, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")

class OrganizationCreate(BaseModel):
    slug: str = Field(min_length=2, max_length=63, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    display_name: str = Field(min_length=2, max_length=200)


def current_tenant_principal(
    request: Request,
    tenant_id: str | None = Header(None, alias="X-Tenant-ID", max_length=36),
    principal: Principal = Depends(current_principal),
) -> Principal:
    """Resolve a requested tenant through a verified identity's active membership."""
    store: RunStore = request.app.state.store
    environment = os.getenv("RECRUITRAG_ENV", "development").lower()
    if not tenant_id and environment in {"development", "test"}:
        tenant_id = store.organization_id
    if not tenant_id:
        raise HTTPException(400, "Select an organization using the X-Tenant-ID header.")
    if principal.issuer is None:
        raise HTTPException(403, "The authenticated identity has no verified issuer.")
    try:
        membership = store.membership_details(issuer=principal.issuer, subject=principal.subject, tenant_id=tenant_id)
    except SQLAlchemyError as error:
        raise HTTPException(503, "Organization membership could not be verified.") from error
    if membership is None:
        raise HTTPException(403, "You do not have an active membership in this organization.")
    return Principal(
        subject=principal.subject,
        roles=frozenset({membership["role"]}),
        email=principal.email,
        email_verified=principal.email_verified,
        issuer=principal.issuer,
        tenant_id=tenant_id,
        user_id=membership["user_id"],
    )


def require_tenant_viewer(principal: Principal = Depends(current_tenant_principal)) -> Principal:
    # Run-level endpoints predate requisition assignments, so limit them to
    # organization-wide roles until resource-level authorization is available.
    if not principal.roles.intersection({"admin", "recruiter", "hiring_manager", "interviewer", "viewer"}):
        raise HTTPException(403, "Organization access is required.")
    return principal


def require_tenant_recruiter(principal: Principal = Depends(current_tenant_principal)) -> Principal:
    if not principal.roles.intersection({"admin", "recruiter"}):
        raise HTTPException(403, "Recruiter access is required.")
    return principal


def require_tenant_admin(principal: Principal = Depends(current_tenant_principal)) -> Principal:
    if "admin" not in principal.roles:
        raise HTTPException(403, "Administrator access is required.")
    return principal


def _stripe_price_catalog() -> list[dict[str, str]]:
    plans = []
    for key, price_id in sorted(os.environ.items()):
        if not re.fullmatch(r"STRIPE_PRICE_[A-Z0-9_]+", key) or not re.fullmatch(r"price_[A-Za-z0-9]+", price_id):
            continue
        plan_id = key.removeprefix("STRIPE_PRICE_").lower()
        plans.append({"plan_id": plan_id, "name": plan_id.replace("_", " ").title(), "price_id": price_id})
    return plans


def _stripe_client() -> stripe.StripeClient:
    secret_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
    if not secret_key:
        raise HTTPException(503, "Billing is not configured: STRIPE_SECRET_KEY is missing.")
    return stripe.StripeClient(secret_key, max_network_retries=2)


def _billing_urls() -> tuple[str, str]:
    base_url = os.getenv("RECRUITRAG_WEB_URL", "").strip().rstrip("/")
    if not re.fullmatch(r"https?://[^/\s]+", base_url) or "?" in base_url or "#" in base_url:
        raise HTTPException(503, "Billing is not configured: set RECRUITRAG_WEB_URL to the workspace origin.")
    if os.getenv("RECRUITRAG_ENV", "development").lower() not in {"development", "test"} and not base_url.startswith("https://"):
        raise HTTPException(503, "Production billing requires an HTTPS RECRUITRAG_WEB_URL.")
    return f"{base_url}/?billing=success", f"{base_url}/?billing=cancelled"


def _tenant_store(request: Request, principal: Principal) -> RunStore:
    if principal.tenant_id is None:
        raise HTTPException(403, "An active organization context is required.")
    return request.app.state.store.for_tenant(principal.tenant_id)


def _public_tenant_store(request: Request, tenant_id: str) -> RunStore:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", tenant_id):
        raise HTTPException(404, "Careers page not found.")
    try:
        return request.app.state.store.for_tenant(tenant_id)
    except ValueError as error:
        raise HTTPException(404, "Careers page not found.") from error


def _production_settings() -> bool:
    environment = os.getenv("RECRUITRAG_ENV", "development").lower()
    validate_auth_configuration()
    validate_public_url()
    production = environment not in {"development", "test"}
    if production:
        database_url = os.getenv("DATABASE_URL", "")
        if not database_url.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
            raise RuntimeError("Non-development deployments require DATABASE_URL to point to PostgreSQL.")
        if os.getenv("RECRUITRAG_AUTH_MODE", "").lower() != "oidc":
            raise RuntimeError("Non-development deployments require OIDC authentication.")
    return production


def _public_result(result: ScreeningResult) -> dict[str, Any]:
    return {
        "job_title": result.job_title,
        "backend": result.backend,
        "blind": result.blind,
        "notes": result.notes,
        "ranking": rows(result),
        "details": {score.candidate_id: score.to_dict() for score in result.scores},
    }


def _safe_upload_name(filename: str | None, position: int) -> str:
    raw_name = (filename or f"resume_{position}.txt").replace("\\", "/").split("/")[-1]
    stem = PurePosixPath(raw_name).stem.strip()
    return stem[:100] or f"resume_{position}"


def _requirements_data(result: ScreeningResult) -> list[dict[str, Any]]:
    return [{"text": requirement.text, "kind": requirement.kind, "skills": requirement.skills} for requirement in result.requirements]


def create_app(store: RunStore | None = None) -> FastAPI:
    production = _production_settings()
    if production:
        logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    public_limits = limits_from_environment()
    run_store = store or store_from_environment()
    if not production:
        run_store.create_schema()

    app = FastAPI(
        title="RecruitRAG",
        version="0.2.0",
        description="Tenant-scoped, human-reviewed recruiting evidence workspace.",
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    app.state.store = run_store

    @app.middleware("http")
    async def operational_headers(request: Request, call_next):
        supplied_id = request.headers.get("x-request-id", "").strip()
        request_id = supplied_id if REQUEST_ID_PATTERN.fullmatch(supplied_id) else uuid.uuid4().hex
        started = time.monotonic()
        try:
            response = await call_next(request)
        except Exception as error:  # noqa: BLE001 - the last chance to answer and report
            # Code locations only: the message could quote applicant data.
            logger.error("unhandled error request_id=%s type=%s\n%s", request_id, type(error).__name__,
                         alerts.trace(error))
            alerts.alert("api", alerts.where(error))
            response = JSONResponse({"detail": "Something went wrong on our side. Try again in a minute."}, status_code=500)
        # The route's template, because real paths can hold a candidate's private link.
        route = getattr(request.scope.get("route"), "path", "unmatched")
        elapsed_ms = round((time.monotonic() - started) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        logger.info(
            "request request_id=%s method=%s path=%s status=%s duration_ms=%s",
            request_id,
            request.method,
            route,
            response.status_code,
            elapsed_ms,
        )
        return response

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
        # Only the type is logged: driver messages can include row values.
        original = getattr(error, "orig", None)
        logger.error("database error method=%s path=%s type=%s cause=%s", request.method,
                     getattr(request.scope.get("route"), "path", "unmatched"), type(error).__name__, type(original).__name__)
        alerts.alert("api", f"database error ({type(original or error).__name__})")
        return JSONResponse({"detail": "The database could not complete the request. Try again."}, status_code=503)

    @app.get("/health")
    def health(request: Request) -> dict[str, str]:
        try:
            request.app.state.store.check()
        except SQLAlchemyError as error:
            raise HTTPException(503, "The screening database is unavailable.") from error
        return {"status": "ok"}

    @app.get("/ready")
    def readiness(request: Request) -> dict[str, Any]:
        try:
            request.app.state.store.check()
        except SQLAlchemyError as error:
            raise HTTPException(503, "RecruitRAG is not ready.") from error
        if production:
            try:
                protect_payload({"readiness": True})
            except (RuntimeError, ValueError) as error:
                raise HTTPException(503, "RecruitRAG encryption configuration is not ready.") from error
        return {
            "status": "ready",
            "database": "ok",
            "encryption": "ok" if production else "development",
        }

    @app.get("/status")
    def service_status(request: Request, response: Response) -> dict[str, Any]:
        """Public answer for uptime monitors: 200 when all is well, 503 naming the failing part."""
        response.headers["Cache-Control"] = "no-store"
        found = problems(request.app.state.store)
        response.status_code = 503 if found else 200
        return {"status": "attention" if found else "ok", "problems": found}

    @app.get("/organizations")
    def list_organizations(
        request: Request,
        response: Response,
        principal: Principal = Depends(current_principal),
    ) -> list[dict[str, str]]:
        response.headers["Cache-Control"] = "no-store"
        if principal.issuer is None:
            raise HTTPException(403, "The authenticated identity has no verified issuer.")
        try:
            return request.app.state.store.organizations_for_identity(
                issuer=principal.issuer,
                subject=principal.subject,
            )
        except SQLAlchemyError as error:
            raise HTTPException(503, "Organization memberships could not be loaded.") from error

    @app.post("/organizations", status_code=201)
    def create_organization(
        body: OrganizationCreate,
        request: Request,
        response: Response,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        if principal.email is None:
            alerts.alert("api", "sign-in tokens have no email claim; add email and email_verified to the WorkOS JWT template")
        if principal.issuer is None or principal.email is None or not principal.email_verified:
            raise HTTPException(403, "A verified email address is required to create an organization.")
        owned = [item for item in request.app.state.store.organizations_for_identity(
            issuer=principal.issuer, subject=principal.subject) if item["role"] == "admin"]
        if len(owned) >= MAX_ORGANIZATIONS_PER_PERSON:
            raise HTTPException(409, f"You already manage {len(owned)} organizations. Contact support to add another.")
        display_name = body.display_name.strip()
        if len(display_name) < 2:
            raise HTTPException(422, "An organization name must contain at least two characters.")
        try:
            return request.app.state.store.create_organization_for_identity(
                tenant_id=uuid.uuid4().hex,
                slug=body.slug,
                display_name=display_name,
                issuer=principal.issuer,
                subject=principal.subject,
                email=principal.email,
            )
        except IntegrityError as error:
            raise HTTPException(409, "That organization URL is already in use.") from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The organization could not be created.") from error

    @app.get("/organization/members")
    def list_organization_members(
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_admin),
    ) -> list[dict[str, Any]]:
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).list_organization_members()

    @app.patch("/organization/members/{membership_id}")
    def update_organization_member(
        membership_id: str,
        body: OrganizationMembershipUpdate,
        request: Request,
        principal: Principal = Depends(require_tenant_admin),
    ) -> dict[str, Any]:
        if not body.model_fields_set.intersection({"role", "status"}):
            raise HTTPException(422, "Provide a role or membership status to update.")
        try:
            result = _tenant_store(request, principal).update_organization_membership(
                membership_id,
                role=body.role,
                status=body.status,
                actor_sub=principal.subject,
            )
        except TenantMembershipConflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The organization membership could not be updated.") from error
        if result is None:
            raise HTTPException(404, "Organization member not found.")
        return result

    @app.get("/organization/invitations")
    def list_organization_invitations(
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_admin),
    ) -> list[dict[str, Any]]:
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).list_tenant_invitations()

    @app.post("/organization/invitations", status_code=201)
    def create_organization_invitation(
        body: OrganizationInvitationCreate,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_admin),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        if principal.user_id is None:
            raise HTTPException(403, "An active user membership is required.")
        email = body.email.strip().casefold()
        if not email:
            raise HTTPException(422, "An invitation email cannot be blank.")
        try:
            return _tenant_store(request, principal).create_tenant_invitation(
                email,
                body.role,
                principal.user_id,
                principal.subject,
            )
        except TenantInvitationError as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except IntegrityError as error:
            raise HTTPException(409, "A pending invitation already exists for this email.") from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The organization invitation could not be created.") from error

    @app.delete("/organization/invitations/{invitation_id}", status_code=204)
    def revoke_organization_invitation(
        invitation_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_admin),
    ) -> Response:
        try:
            revoked = _tenant_store(request, principal).revoke_tenant_invitation(
                invitation_id,
                principal.subject,
            )
        except SQLAlchemyError as error:
            raise HTTPException(503, "The organization invitation could not be revoked.") from error
        if not revoked:
            raise HTTPException(404, "Pending organization invitation not found.")
        return Response(status_code=204)

    @app.post("/organizations/invitations/accept")
    def accept_organization_invitation(
        body: OrganizationInvitationAccept,
        request: Request,
        response: Response,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, str]:
        response.headers["Cache-Control"] = "no-store"
        if principal.issuer is None or principal.email is None or not principal.email_verified:
            raise HTTPException(403, "A verified email address is required to accept an invitation.")
        try:
            return request.app.state.store.accept_tenant_invitation(
                body.token,
                issuer=principal.issuer,
                subject=principal.subject,
                email=principal.email,
            )
        except TenantInvitationError as error:
            raise HTTPException(409, str(error)) from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The organization invitation could not be accepted.") from error

    @app.post("/workflows", status_code=201)
    def publish_workflow(
        body: WorkflowPublish, request: Request,
        principal: Principal = Depends(require_tenant_admin),
    ) -> dict[str, Any]:
        if principal.user_id is None:
            raise HTTPException(403, "An active user membership is required.")
        stages = [{
            "key": stage.key,
            "label": stage.label.strip(),
            "outcome": stage.outcome,
        } for stage in body.stages]
        if len({stage["key"] for stage in stages}) != len(stages) or any(not stage["label"] for stage in stages):
            raise HTTPException(422, "Stage keys must be unique and labels cannot be blank.")
        transitions = [{"from_key": transition.from_key, "to_key": transition.to_key}
                       for transition in body.transitions]
        stage_keys = {stage["key"] for stage in stages}
        if any(transition["from_key"] not in stage_keys or transition["to_key"] not in stage_keys
               or transition["from_key"] == transition["to_key"] for transition in transitions):
            raise HTTPException(422, "Workflow transitions must reference two different published stages.")
        if len({(transition["from_key"], transition["to_key"]) for transition in transitions}) != len(transitions):
            raise HTTPException(422, "Workflow transitions must be unique.")
        try:
            return _tenant_store(request, principal).publish_workflow(
                body.key, stages, principal.subject, principal.user_id, transitions,
            )
        except IntegrityError as error:
            raise HTTPException(409, "A workflow version was published concurrently. Retry.") from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The workflow could not be published.") from error

    @app.get("/workflows")
    def list_workflows(request: Request, principal: Principal = Depends(require_tenant_viewer)) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_workflows()

    @app.post("/automation/rules", status_code=201)
    def publish_automation_rule(
        body: AutomationRuleCreate, request: Request,
        principal: Principal = Depends(require_tenant_admin),
    ) -> dict[str, Any]:
        if principal.user_id is None:
            raise HTTPException(403, "An active user membership is required.")
        return _tenant_store(request, principal).publish_automation_rule(
            body.key,
            body.event,
            {"to_stage": body.to_stage},
            {"type": body.action, "title": body.title.strip(), "due_in_hours": body.due_in_hours},
            principal.subject,
            principal.user_id,
        )

    @app.get("/automation/rules")
    def list_automation_rules(
        request: Request,
        principal: Principal = Depends(require_tenant_viewer),
    ) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_automation_rules()

    @app.get("/public/{tenant_id}/jobs")
    def list_public_jobs(
        tenant_id: str,
        request: Request,
        response: Response,
    ) -> list[dict[str, Any]]:
        response.headers["Cache-Control"] = "no-store"
        return _public_tenant_store(request, tenant_id).list_public_jobs()

    @app.get("/public/{tenant_id}/jobs/{public_slug}")
    def get_public_job(
        tenant_id: str,
        public_slug: str,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        job = _public_tenant_store(request, tenant_id).get_public_job(public_slug)
        if job is None:
            raise HTTPException(404, "Job not found.")
        return job

    @app.post("/public/{tenant_id}/jobs/{public_slug}/applications", status_code=201)
    def submit_public_application(
        tenant_id: str,
        public_slug: str,
        request: Request,
        response: Response,
        name: str = Form(..., min_length=1, max_length=200),
        email: str = Form(..., min_length=3, max_length=320),
        phone: str | None = Form(default=None, max_length=40),
        consent: bool = Form(...),
        resume: UploadFile = File(...),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        clean_name = name.strip()
        normalized_email = email.strip().casefold()
        if not clean_name or not PUBLIC_EMAIL_PATTERN.fullmatch(normalized_email):
            raise HTTPException(422, "Enter a valid name and email address.")
        if not consent:
            raise HTTPException(422, "Consent to the privacy notice is required to apply.")
        tenant_store = _public_tenant_store(request, tenant_id)
        job = tenant_store.get_public_job(public_slug)
        if job is None:
            raise HTTPException(404, "Job not found.")
        limits = []
        address = client_address(
            request.client.host if request.client else None,
            ",".join(request.headers.getlist("x-forwarded-for")),
            public_limits.trusted_proxies,
        )
        if public_limits.per_client and address:
            limits.append((f"apply:client:{client_address_hash(address)}", public_limits.per_client))
        if public_limits.per_organization:
            limits.append(("apply:organization", public_limits.per_organization))
        retry_after = tenant_store.consume_rate_limits(limits, WINDOW_SECONDS) if limits else None
        if retry_after is not None:
            logger.warning("public application rate limit reached tenant=%s", tenant_id)
            minutes = max(1, -(-retry_after // 60))
            raise HTTPException(
                429,
                f"Too many applications were submitted. Try again in {minutes} minute{'' if minutes == 1 else 's'}.",
                headers={"Retry-After": str(retry_after)},
            )
        filename = PurePosixPath((resume.filename or "resume.txt").replace("\\", "/")).name
        if not filename or len(filename) > 160:
            raise HTTPException(422, "Use a resume filename no longer than 160 characters.")
        data = resume.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "The resume exceeds the 10 MB upload limit.")
        try:
            extracted = read_bytes(filename, data)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        if not extracted.strip() or len(extracted) > 200_000:
            raise HTTPException(422, "The resume must contain between 1 and 200,000 extracted characters.")
        try:
            email_hash = identity_key_hash(normalized_email)
            identity_encrypted = protect_payload({
                "name": clean_name,
                "email": normalized_email,
                "phone": phone.strip() if phone and phone.strip() else None,
            })
            structured = extract_document(extracted)
            document_content_encrypted = protect_payload({
                "filename": filename,
                "text": extracted,
                "structured": structured,
            })
            document_original_encrypted = protect_payload({
                "data": base64.b64encode(data).decode("ascii"),
            })
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, "Candidate data could not be protected.") from error
        try:
            result = tenant_store.create_application(
                requisition_id=job["requisition_id"],
                application_id=uuid.uuid4().hex,
                candidate_id=uuid.uuid4().hex,
                identity_encrypted=identity_encrypted,
                identity_key_hash=email_hash,
                source="careers_portal",
                actor_sub="public:careers_portal",
                consent_at=datetime.now(timezone.utc),
                privacy_notice_version=PUBLIC_APPLICATION_PRIVACY_NOTICE_VERSION,
                document_content_encrypted=document_content_encrypted,
                document_original_encrypted=document_original_encrypted,
                document_skills=indexed_skill_mentions(extracted),
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        except IntegrityError as error:
            raise HTTPException(409, "The application conflicted with another submission. Please retry.") from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The application could not be saved. Please try again later.") from error
        if result is None:
            raise HTTPException(404, "Job not found.")
        response.status_code = 200 if result["duplicate"] else 201
        return {
            "application_id": result["application_id"],
            "message": "Your application has been received.",
            "duplicate": result["duplicate"],
        }

    @app.post("/requisitions/{requisition_id}/publish")
    def publish_requisition(
        requisition_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        try:
            result = _tenant_store(request, principal).publish_requisition(requisition_id, principal.subject)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The requisition could not be published.") from error
        if result is None:
            raise HTTPException(404, "Requisition not found.")
        return result

    @app.post("/requisitions/{requisition_id}/unpublish")
    def unpublish_requisition(
        requisition_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        try:
            result = _tenant_store(request, principal).unpublish_requisition(requisition_id, principal.subject)
        except SQLAlchemyError as error:
            raise HTTPException(503, "The requisition could not be unpublished.") from error
        if result is None:
            raise HTTPException(404, "Requisition not found.")
        return result

    @app.post("/requisitions", status_code=201)
    def create_requisition(
        body: RequisitionCreate,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        title = body.title.strip()
        if not title:
            raise HTTPException(422, "A requisition title cannot be blank.")
        if principal.user_id is None:
            raise HTTPException(403, "An active user membership is required to create a requisition.")
        try:
            return _tenant_store(request, principal).create_requisition(
                requisition_id=uuid.uuid4().hex,
                actor_user_id=principal.user_id,
                actor_sub=principal.subject,
                title=title,
                description=body.description.strip(),
                department=body.department.strip() if body.department and body.department.strip() else None,
                location=body.location.strip() if body.location and body.location.strip() else None,
                employment_type=body.employment_type,
                workflow_id=body.workflow_id,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except IntegrityError as error:
            raise HTTPException(422, "The selected workflow is unavailable in this organization.") from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The requisition could not be saved.") from error

    @app.get("/requisitions")
    def list_requisitions(
        request: Request,
        limit: int = 50,
        principal: Principal = Depends(require_tenant_viewer),
    ) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_requisitions(principal.subject, limit)

    @app.get("/requisitions/{requisition_id}")
    def get_requisition(
        requisition_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_viewer),
    ) -> dict[str, Any]:
        requisition = _tenant_store(request, principal).get_requisition(requisition_id, principal.subject)
        if requisition is None:
            raise HTTPException(404, "Requisition not found.")
        return requisition

    @app.post("/requisitions/{requisition_id}/submit")
    def submit_requisition(
        requisition_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        if principal.user_id is None:
            raise HTTPException(403, "An active user membership is required.")
        try:
            approval = _tenant_store(request, principal).submit_requisition_for_approval(
                requisition_id=requisition_id,
                requester_user_id=principal.user_id,
                actor_sub=principal.subject,
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The requisition could not be submitted.") from error
        if approval is None:
            raise HTTPException(404, "Requisition not found.")
        return approval

    @app.get("/requisitions/{requisition_id}/approvals")
    def list_requisition_approvals(
        requisition_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_viewer),
    ) -> list[dict[str, Any]]:
        approvals = _tenant_store(request, principal).list_requisition_approvals(requisition_id, principal.subject)
        if approvals is None:
            raise HTTPException(404, "Requisition not found.")
        return approvals

    @app.post("/requisitions/{requisition_id}/approvals/{approval_id}/decision")
    def decide_requisition_approval(
        requisition_id: str,
        approval_id: str,
        body: RequisitionDecision,
        request: Request,
        principal: Principal = Depends(require_tenant_admin),
    ) -> dict[str, Any]:
        if principal.user_id is None:
            raise HTTPException(403, "An active user membership is required.")
        if body.decision == "rejected" and not (body.reason and body.reason.strip()):
            raise HTTPException(422, "A rejection reason is required.")
        try:
            decision = _tenant_store(request, principal).decide_requisition_approval(
                requisition_id=requisition_id,
                approval_id=approval_id,
                approver_user_id=principal.user_id,
                actor_sub=principal.subject,
                decision=body.decision,
                reason=body.reason,
            )
        except RequisitionSelfApproval as error:
            raise HTTPException(403, str(error)) from error
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The approval decision could not be saved.") from error
        if decision is None:
            raise HTTPException(404, "Requisition approval not found.")
        return decision

    @app.post("/requisitions/{requisition_id}/applications", status_code=201)
    def create_application(
        requisition_id: str,
        body: ApplicationCreate,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        if not body.name.strip() or not body.email.strip():
            raise HTTPException(422, "Candidate name and email cannot be blank.")
        try:
            result = _tenant_store(request, principal).create_application(
                requisition_id=requisition_id,
                application_id=uuid.uuid4().hex,
                candidate_id=uuid.uuid4().hex,
                identity_encrypted=protect_payload({
                    "name": body.name.strip(), "email": body.email.strip(),
                    "phone": body.phone.strip() if body.phone and body.phone.strip() else None,
                }),
                identity_key_hash=identity_key_hash(body.email),
                source=body.source.strip() if body.source and body.source.strip() else None,
                actor_sub=principal.subject,
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        except IntegrityError as error:
            raise HTTPException(409, "This candidate application conflicts with an existing record.") from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The application could not be saved.") from error
        if result is None:
            raise HTTPException(404, "Requisition not found.")
        return result

    @app.get("/pipeline")
    def pipeline(request: Request, response: Response,
                 principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return autopilot.board(_tenant_store(request, principal))

    @app.get("/autopilot/activity")
    def autopilot_activity(request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        return autopilot.activity(_tenant_store(request, principal))

    @app.get("/requisitions/{requisition_id}/autopilot")
    def get_autopilot(requisition_id: str, request: Request,
                      principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        result = autopilot.get_settings(_tenant_store(request, principal), requisition_id)
        if result is None:
            raise HTTPException(404, "Requisition not found.")
        return result

    @app.put("/requisitions/{requisition_id}/autopilot")
    def update_autopilot(requisition_id: str, body: AutopilotUpdate, request: Request,
                         principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        values = {**body.model_dump(), "interviewer": body.interviewer.strip(),
                  "interviewer_email": body.interviewer_email.strip(), "meeting_link": body.meeting_link.strip(),
                  "weekdays": sorted(set(body.weekdays))}
        if body.decline_score >= body.advance_score:
            raise HTTPException(422, "The advance score must be higher than the decline score.")
        if (body.end_hour - body.start_hour) * 60 < body.duration_minutes:
            raise HTTPException(422, "Interview hours must fit at least one interview.")
        if values["interviewer_email"] and not re.fullmatch(r"[^@\s<>,;:]+@[^@\s<>,;:]+\.[^@\s<>,;:]+", values["interviewer_email"]):
            raise HTTPException(422, "Enter a valid interviewer email address.")
        if values["meeting_link"] and not re.fullmatch(r"https://[^\s]+", values["meeting_link"]):
            raise HTTPException(422, "The meeting link must start with https://.")
        if body.enabled and not values["interviewer"]:
            raise HTTPException(422, "Choose an interviewer before turning autopilot on.")
        try:
            ZoneInfo(body.timezone)
        except (ZoneInfoNotFoundError, ValueError, OSError) as error:
            raise HTTPException(422, "Choose a valid time zone, such as Europe/London.") from error
        result = autopilot.save_settings(_tenant_store(request, principal), requisition_id, values, principal.subject)
        if result is None:
            raise HTTPException(404, "Requisition not found.")
        return result

    @app.get("/applications/{application_id}/assessment")
    def get_assessment(application_id: str, request: Request, response: Response,
                       principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        result = autopilot.assessment(_tenant_store(request, principal), application_id)
        if result is None:
            raise HTTPException(404, "This application has not been assessed.")
        return result

    @app.post("/applications/{application_id}/assess")
    def assess_application(application_id: str, request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        tenant_store = _tenant_store(request, principal)
        try:
            result = autopilot.assess(tenant_store, application_id)
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, "The resume could not be decrypted.") from error
        if result is None:
            raise HTTPException(404, "Application not found.")
        return autopilot.assessment(tenant_store, application_id) or {}

    @app.post("/applications/{application_id}/decision", status_code=204)
    def decide_application(application_id: str, body: ApplicationDecision, request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> Response:
        tenant_store = _tenant_store(request, principal)
        try:
            done = (autopilot.advance(tenant_store, application_id, principal.subject) if body.decision == "advance"
                    else autopilot.decline(tenant_store, application_id, principal.subject, body.reason))
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if not done:
            raise HTTPException(404, "Application not found.")
        return Response(status_code=204)

    @app.post("/applications/{application_id}/offer", status_code=204)
    def send_offer(application_id: str, body: OfferSend, request: Request,
                   principal: Principal = Depends(require_tenant_admin)) -> Response:
        if not body.terms.strip():
            raise HTTPException(422, "Offer terms cannot be blank.")
        try:
            sent = hire.send_offer(_tenant_store(request, principal), application_id, body.terms.strip(), principal.subject)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if not sent:
            raise HTTPException(404, "Application not found.")
        return Response(status_code=204)

    @app.get("/public/{tenant_id}/scorecard/{token}")
    def view_scorecard(tenant_id: str, token: str, request: Request, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        result = hire.scorecard_details(_public_tenant_store(request, tenant_id), token)
        if result is None:
            raise HTTPException(404, "This scorecard link is not valid or has expired.")
        return result

    @app.post("/public/{tenant_id}/scorecard/{token}", status_code=204)
    def submit_scorecard(tenant_id: str, token: str, body: Scorecard, request: Request) -> Response:
        if not body.notes.strip():
            raise HTTPException(422, "Add a short note to support your ratings.")
        try:
            done = hire.submit_scorecard(_public_tenant_store(request, tenant_id), token, body.ratings,
                                         body.notes.strip(), body.recommendation)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if not done:
            raise HTTPException(404, "This scorecard link is not valid or has expired.")
        return Response(status_code=204)

    @app.get("/public/{tenant_id}/offer/{token}")
    def view_offer(tenant_id: str, token: str, request: Request, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        result = hire.offer_details(_public_tenant_store(request, tenant_id), token)
        if result is None:
            raise HTTPException(404, "This offer link is not valid or has expired.")
        return result

    @app.post("/public/{tenant_id}/offer/{token}")
    def answer_offer(tenant_id: str, token: str, body: OfferAnswer, request: Request) -> dict[str, str]:
        try:
            answer = hire.answer_offer(_public_tenant_store(request, tenant_id), token, body.accept)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if answer is None:
            raise HTTPException(404, "This offer link is not valid or has expired.")
        return {"status": answer}

    @app.post("/communications/{communication_id}/send", status_code=202)
    def send_communication(communication_id: str, request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, str]:
        if not autopilot.email_configured():
            raise HTTPException(409, "Email is not connected. Set SMTP_HOST and SMTP_FROM first.")
        queued = autopilot.queue_email(_tenant_store(request, principal), communication_id, principal.subject)
        if queued is None:
            raise HTTPException(404, "Message not found.")
        if not queued:
            raise HTTPException(409, "Only draft emails can be sent.")
        return {"status": "queued"}

    @app.get("/public/{tenant_id}/booking/{token}")
    def view_booking(tenant_id: str, token: str, request: Request, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        result = autopilot.booking_details(_public_tenant_store(request, tenant_id), token)
        if result is None:
            raise HTTPException(404, "This booking link is not valid or has expired.")
        return result

    @app.post("/public/{tenant_id}/booking/{token}", status_code=201)
    def create_booking(tenant_id: str, token: str, body: InterviewBooking, request: Request) -> dict[str, str]:
        try:
            booked = autopilot.book(_public_tenant_store(request, tenant_id), token, body.starts_at)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if booked is None:
            raise HTTPException(404, "This booking link is not valid or has expired.")
        return {"booked_at": booked}

    @app.get("/requisitions/{requisition_id}/applications")
    def list_applications(
        requisition_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_viewer),
    ) -> list[dict[str, Any]]:
        result = _tenant_store(request, principal).list_applications(requisition_id, principal.subject)
        if result is None:
            raise HTTPException(404, "Requisition not found.")
        return result

    @app.get("/candidates")
    def list_candidates(
        request: Request,
        response: Response,
        limit: int = 50,
        offset: int = 0,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Use a limit from 1 to 100 and a nonnegative offset.")
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).list_candidates(limit, offset)

    @app.get("/candidates/{candidate_id}")
    def get_candidate_profile(
        candidate_id: str,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        profile = _tenant_store(request, principal).get_candidate_profile(candidate_id, principal.subject)
        if profile is None:
            raise HTTPException(404, "Candidate not found.")
        try:
            identity = unprotect_payload(profile.pop("identity_encrypted"))
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, "Candidate identity could not be decrypted.") from error
        return {**profile, "identity": identity}

    @app.get("/candidates/{candidate_id}/export")
    def export_candidate(
        candidate_id: str,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_admin),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        try:
            exported = _tenant_store(request, principal).export_candidate_data(candidate_id, principal.subject)
        except UnreadableScreeningRun as error:
            raise HTTPException(503, f"{error}, so nothing was exported.") from error
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, "Some candidate data could not be decrypted, so nothing was exported.") from error
        if exported is None:
            raise HTTPException(404, "Candidate not found.")
        return exported

    @app.get("/candidates/{candidate_id}/screening-matches")
    def candidate_screening_matches(
        candidate_id: str,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_admin),
    ) -> dict[str, int]:
        response.headers["Cache-Control"] = "no-store"
        try:
            matches = _tenant_store(request, principal).candidate_screening_matches(candidate_id)
        except UnreadableScreeningRun as error:
            raise HTTPException(503, f"{error}.") from error
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, "Candidate data could not be decrypted.") from error
        if matches is None:
            raise HTTPException(404, "Candidate not found.")
        return matches

    @app.delete("/candidates/{candidate_id}", status_code=204)
    def delete_candidate(
        candidate_id: str,
        request: Request,
        name_matches: Literal["erase", "keep"] | None = None,
        principal: Principal = Depends(require_tenant_admin),
    ) -> Response:
        try:
            deleted = _tenant_store(request, principal).delete_candidate_data(
                candidate_id, principal.subject, None if name_matches is None else name_matches == "erase",
            )
        except PossibleScreeningMatches as error:
            raise HTTPException(409, f"{error} Nothing was deleted.") from error
        except UnreadableScreeningRun as error:
            raise HTTPException(503, f"{error}, so nothing was deleted.") from error
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, "Some candidate data could not be decrypted, so nothing was deleted.") from error
        if not deleted:
            raise HTTPException(404, "Candidate not found.")
        return Response(status_code=204)

    @app.get("/applications/{application_id}/identity")
    def reveal_application_identity(
        application_id: str,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        encrypted = _tenant_store(request, principal).get_application_identity(application_id, principal.subject)
        if encrypted is None:
            raise HTTPException(404, "Application not found.")
        try:
            return unprotect_payload(encrypted)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(503, "Candidate identity could not be decrypted.") from error

    @app.post("/applications/{application_id}/stage")
    def change_application_stage(
        application_id: str,
        body: ApplicationStageChange,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        stage_key = body.stage_key.strip()
        if not stage_key:
            raise HTTPException(422, "Stage cannot be blank.")
        if body.status in {"rejected", "withdrawn"} and not (body.reason and body.reason.strip()):
            raise HTTPException(422, "A reason is required when closing an application.")
        try:
            result = _tenant_store(request, principal).transition_application(
                application_id, stage_key=stage_key, status=body.status,
                reason=body.reason.strip() if body.reason and body.reason.strip() else None,
                actor_sub=principal.subject,
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        except SQLAlchemyError as error:
            raise HTTPException(503, "The application stage could not be saved.") from error
        if result is None:
            raise HTTPException(404, "Application not found.")
        return result

    @app.get("/runs")
    def list_runs(
        request: Request,
        principal: Principal = Depends(require_tenant_viewer),
    ) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_runs(principal.subject)

    @app.get("/runs/{run_id}")
    def get_run(
        run_id: str,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_viewer),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        run = _tenant_store(request, principal).get_run(run_id, principal.subject)
        if run is None:
            raise HTTPException(404, "Screening run not found or expired.")
        payload = _unprotect_run(run)
        return payload["result"] | {
            "session_id": run["run_id"],
            "created_at": run["created_at"],
            "expires_at": run["expires_at"],
        }

    @app.get("/integrations/applications/export")
    def export_applications(request: Request, updated_since: datetime, limit: int = 100, offset: int = 0,
                            principal: Principal = Depends(require_tenant_recruiter)) -> list[dict[str, Any]]:
        if updated_since.utcoffset() is None or not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Use a timestamp with a time zone, limit 1 to 100 and nonnegative offset.")
        return _tenant_store(request, principal).export_applications(updated_since.astimezone(timezone.utc), limit, offset)

    @app.post("/integrations/connectors", status_code=201)
    def create_connector(body: ConnectorCreate, request: Request,
                         principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        if not body.external_account.strip():
            raise HTTPException(422, "External account cannot be blank.")
        return _tenant_store(request, principal).create_connector(
            body.provider, body.kind, body.external_account.strip(), principal.subject,
        )

    @app.get("/integrations/connectors")
    def list_connectors(request: Request,
                        principal: Principal = Depends(require_tenant_recruiter)) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_connectors()

    @app.post("/integrations/connectors/{connector_id}/disable")
    def disable_connector(connector_id: str, request: Request,
                          principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        result = _tenant_store(request, principal).disable_connector(connector_id, principal.subject)
        if result is None:
            raise HTTPException(404, "Connector not found.")
        return result

    @app.post("/integrations/connectors/{connector_id}/sync")
    def run_connector_sync(connector_id: str, request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        result = _tenant_store(request, principal).run_connector_sync(connector_id, principal.subject)
        if result is None:
            raise HTTPException(404, "Connector not found.")
        return result

    @app.get("/integrations/connectors/{connector_id}/sync-runs")
    def list_connector_syncs(connector_id: str, request: Request,
                             principal: Principal = Depends(require_tenant_recruiter)) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_connector_syncs(connector_id)

    @app.post("/integrations/applications")
    def import_application(body: ExternalApplicationCreate, request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if not body.name.strip() or not body.email.strip() or not body.external_id.strip():
            raise HTTPException(422, "Name, email and external ID cannot be blank.")
        try:
            result = _tenant_store(request, principal).import_application(
                body.provider, body.external_id.strip(), body.requisition_id,
                protect_payload({"name": body.name.strip(), "email": body.email.strip(), "phone": None}),
                principal.subject,
                identity_key_hash(body.email),
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        except IntegrityError as error:
            raise HTTPException(409, "The external reference was imported concurrently. Retry the request.") from error
        if result is None:
            raise HTTPException(404, "Requisition not found.")
        return result

    @app.post("/pilot/feedback", status_code=201)
    def submit_pilot_feedback(body: PilotFeedbackCreate, request: Request,
                              principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if not body.description.strip():
            raise HTTPException(422, "Feedback cannot be blank.")
        return _tenant_store(request, principal).add_pilot_feedback(
            body.category, body.priority, body.description.strip(), principal.subject)

    @app.get("/pilot/feedback")
    def list_pilot_feedback(request: Request, limit: int = 50,
                            principal: Principal = Depends(require_tenant_admin)) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100:
            raise HTTPException(422, "Use a limit from 1 to 100.")
        return _tenant_store(request, principal).list_pilot_feedback(limit)

    @app.post("/pilot/feedback/{feedback_id}/status")
    def update_pilot_feedback(feedback_id: str, body: PilotFeedbackUpdate, request: Request,
                              principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        result = _tenant_store(request, principal).update_pilot_feedback(feedback_id, body.status, principal.subject)
        if result is None:
            raise HTTPException(404, "Feedback not found.")
        return result

    @app.get("/usage")
    def usage(request: Request, month: str | None = None,
              principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        if month is None:
            now = datetime.now(timezone.utc)
            month = f"{now.year:04d}-{now.month:02d}"
        try:
            start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
            if month != start.strftime("%Y-%m") or start.year >= 9999:
                raise ValueError
            end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
        except ValueError as error:
            raise HTTPException(422, "Use a month in YYYY-MM format.") from error
        return {"month": month, "counts": _tenant_store(request, principal).monthly_usage(start, end)}

    @app.get("/analytics")
    @app.get("/operations/summary")
    def operations_summary(request: Request, response: Response, month: str | None = None,
                           principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        if month is None:
            now = datetime.now(timezone.utc)
            month = f"{now.year:04d}-{now.month:02d}"
        try:
            start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
            if month != start.strftime("%Y-%m") or start.year >= 9999:
                raise ValueError
            end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
        except ValueError as error:
            raise HTTPException(422, "Use a month in YYYY-MM format.") from error
        store = _tenant_store(request, principal)
        return {
            "month": month,
            "usage": store.monthly_usage(start, end),
            "analytics": store.operational_analytics(start, end),
        }

    @app.get("/analytics/export")
    def analytics_export(request: Request, month: str | None = None,
                         principal: Principal = Depends(require_tenant_admin)) -> Response:
        if month is None:
            now = datetime.now(timezone.utc)
            month = f"{now.year:04d}-{now.month:02d}"
        try:
            start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
            if month != start.strftime("%Y-%m"):
                raise ValueError
            end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
        except ValueError as error:
            raise HTTPException(422, "Use a month in YYYY-MM format.") from error
        store = _tenant_store(request, principal)
        usage = store.monthly_usage(start, end)
        analytics = store.operational_analytics(start, end)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["metric", "category", "value"])
        for category, value in usage.items():
            writer.writerow(["usage", category, value])
        for section in ("requisitions", "interviews", "offers", "jobs"):
            for category, value in analytics[section].items():
                writer.writerow([section, category, value])
        for category, value in analytics["applications"]["status"].items():
            writer.writerow(["application_status", category, value])
        for category, value in analytics["applications"]["stages"].items():
            writer.writerow(["application_stage", category, value])
        for category in ("open_feedback", "audit_events"):
            writer.writerow(["operations", category, analytics[category]])
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="recruitrag-{month}.csv"',
                "Cache-Control": "no-store",
            },
        )

    @app.get("/billing/plans")
    def billing_plans(principal: Principal = Depends(require_tenant_admin)) -> list[dict[str, str]]:
        return _stripe_price_catalog()

    @app.get("/billing")
    def billing_summary(request: Request, response: Response,
                        principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).billing_summary()

    @app.post("/billing/checkout")
    def billing_checkout(body: BillingCheckoutCreate, request: Request,
                         principal: Principal = Depends(require_tenant_admin)) -> dict[str, str]:
        plan = next((item for item in _stripe_price_catalog() if item["price_id"] == body.price_id), None)
        if plan is None:
            raise HTTPException(422, "Select a configured billing plan.")
        success_url, cancel_url = _billing_urls()
        client = _stripe_client()
        account = _tenant_store(request, principal).billing_summary()["subscription"]
        if account and account["stripe_subscription_id"] and account["status"] not in {"canceled", "incomplete_expired"}:
            raise HTTPException(409, "A subscription already exists. Use the billing portal to manage it.")
        params: dict[str, Any] = {
            "mode": "subscription",
            "line_items": [{"price": body.price_id, "quantity": 1}],
            "success_url": success_url,
            "cancel_url": cancel_url,
            "client_reference_id": principal.tenant_id,
            "metadata": {"tenant_id": principal.tenant_id, "price_id": body.price_id},
            "subscription_data": {"metadata": {"tenant_id": principal.tenant_id, "price_id": body.price_id}},
        }
        if account and account["stripe_customer_id"]:
            params["customer"] = account["stripe_customer_id"]
        elif principal.email:
            params["customer_email"] = principal.email
        try:
            session = client.v1.checkout.sessions.create(
                params, options={"idempotency_key": body.idempotency_key},
            )
        except stripe.StripeError as error:
            raise HTTPException(502, "Stripe could not create the checkout session.") from error
        if not session.url:
            raise HTTPException(502, "Stripe returned a checkout session without a URL.")
        return {"checkout_url": session.url, "session_id": session.id}

    @app.post("/billing/portal")
    def billing_portal(request: Request,
                       principal: Principal = Depends(require_tenant_admin)) -> dict[str, str]:
        account = _tenant_store(request, principal).billing_summary()["subscription"]
        if not account or not account["stripe_customer_id"]:
            raise HTTPException(409, "Complete a subscription checkout before opening the billing portal.")
        base_url = os.getenv("RECRUITRAG_WEB_URL", "").strip().rstrip("/")
        if not re.fullmatch(r"https?://[^/\s]+", base_url):
            raise HTTPException(503, "Billing is not configured: set RECRUITRAG_WEB_URL to the workspace origin.")
        if os.getenv("RECRUITRAG_ENV", "development").lower() not in {"development", "test"} and not base_url.startswith("https://"):
            raise HTTPException(503, "Production billing requires an HTTPS RECRUITRAG_WEB_URL.")
        client = _stripe_client()
        try:
            session = client.v1.billing_portal.sessions.create({
                "customer": account["stripe_customer_id"],
                "return_url": f"{base_url}/?billing=portal-return",
            })
        except stripe.StripeError as error:
            raise HTTPException(502, "Stripe could not create the billing portal session.") from error
        return {"portal_url": session.url}

    @app.post("/billing/stripe/webhook", include_in_schema=False)
    async def stripe_webhook(request: Request, stripe_signature: str | None = Header(default=None, alias="Stripe-Signature")) -> dict[str, bool]:
        signing_secret = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
        if not signing_secret:
            raise HTTPException(503, "Billing webhook is not configured: STRIPE_WEBHOOK_SECRET is missing.")
        if not stripe_signature:
            raise HTTPException(400, "Stripe-Signature header is required.")
        payload = await request.body()
        try:
            stripe.Webhook.construct_event(payload, stripe_signature, signing_secret)
            event = json.loads(payload)
        except (stripe.SignatureVerificationError, ValueError) as error:
            raise HTTPException(400, "Invalid Stripe webhook signature or payload.") from error
        event_type = event.get("type")
        event_id = event.get("id")
        event_object = event.get("data", {}).get("object", {})
        supported = (
            event_type == "checkout.session.completed"
            or event_type in {"customer.subscription.created", "customer.subscription.updated",
                              "customer.subscription.deleted"}
            or (isinstance(event_type, str) and event_type.startswith("invoice."))
        )
        if not supported:
            return {"received": True, "processed": False}
        metadata = event_object.get("metadata") or {}
        tenant_id = metadata.get("tenant_id") or event_object.get("client_reference_id")
        if not tenant_id and isinstance(event_type, str) and event_type.startswith("invoice."):
            parent = event_object.get("parent") or {}
            subscription_details = parent.get("subscription_details") or {}
            tenant_id = (subscription_details.get("metadata") or {}).get("tenant_id")
            subscription_id = event_object.get("subscription") or subscription_details.get("subscription")
            if not tenant_id and subscription_id:
                try:
                    subscription = _stripe_client().v1.subscriptions.retrieve(
                        RunStore._stripe_object_id(subscription_id),
                    )
                    tenant_id = subscription.metadata.get("tenant_id")
                except stripe.StripeError as error:
                    raise HTTPException(502, "Stripe subscription metadata could not be retrieved.") from error
        if not isinstance(tenant_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", tenant_id):
            raise HTTPException(400, "Stripe event is missing valid RecruitRAG tenant metadata.")
        if not isinstance(event_id, str):
            raise HTTPException(400, "Stripe event ID is missing.")
        processed = request.app.state.store.for_tenant(tenant_id).apply_stripe_event(
            event_id, event_type, event_object, tenant_id, event.get("created"),
        )
        return {"received": True, "processed": processed}

    @app.get("/jobs")
    def list_jobs(request: Request, limit: int = 50,
                  principal: Principal = Depends(require_tenant_admin)) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100:
            raise HTTPException(422, "Use a limit from 1 to 100.")
        return _tenant_store(request, principal).list_jobs(limit)

    @app.post("/jobs/{job_id}/retry")
    def retry_job(job_id: str, request: Request,
                  principal: Principal = Depends(require_tenant_admin)) -> dict[str, str]:
        if not _tenant_store(request, principal).retry_job(job_id, principal.subject):
            raise HTTPException(409, "Only failed jobs can be retried.")
        return {"job_id": job_id, "status": "queued"}

    @app.post("/applications/{application_id}/offers", status_code=201)
    def create_offer(application_id: str, body: OfferCreate, request: Request,
                     principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if not body.terms.strip():
            raise HTTPException(422, "Offer terms cannot be blank.")
        try:
            result = _tenant_store(request, principal).create_offer(
                application_id, protect_payload({"terms": body.terms.strip()}), principal.subject)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Application not found.")
        return result

    @app.get("/applications/{application_id}/offers")
    def list_offers(application_id: str, request: Request,
                    principal: Principal = Depends(require_tenant_recruiter)) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_offers(application_id)

    @app.post("/applications/{application_id}/communications", status_code=201)
    def create_communication(application_id: str, body: CommunicationCreate, request: Request,
                             principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if not body.subject.strip() or not body.body.strip():
            raise HTTPException(422, "Provide a subject and body.")
        result = _tenant_store(request, principal).create_communication(
            application_id, body.channel, body.subject.strip(),
            protect_payload({"body": body.body.strip()}), principal.subject,
        )
        if result is None:
            raise HTTPException(404, "Application not found.")
        return result

    @app.get("/applications/{application_id}/communications")
    def list_communications(application_id: str, request: Request,
                            principal: Principal = Depends(require_tenant_recruiter)) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_communications(application_id)

    @app.get("/communications/{communication_id}/body")
    def view_communication_body(communication_id: str, request: Request, response: Response,
                                principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        body = _tenant_store(request, principal).communication_body(communication_id, principal.subject)
        if body is None:
            raise HTTPException(404, "Communication not found.")
        return unprotect_payload(body)

    @app.get("/offers/{offer_id}/terms")
    def view_offer_terms(offer_id: str, request: Request, response: Response,
                         principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        terms = _tenant_store(request, principal).offer_terms(offer_id, principal.subject)
        if terms is None:
            raise HTTPException(404, "Offer not found.")
        return unprotect_payload(terms)

    def change_offer(request: Request, principal: Principal, offer_id: str, status: str) -> dict[str, Any]:
        try:
            result = _tenant_store(request, principal).update_offer(offer_id, status, principal.subject)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Offer not found.")
        return result

    @app.post("/offers/{offer_id}/approve")
    def approve_offer(offer_id: str, request: Request,
                      principal: Principal = Depends(require_tenant_admin)) -> dict[str, Any]:
        return change_offer(request, principal, offer_id, "approved")

    @app.post("/offers/{offer_id}/outcome")
    def offer_outcome(offer_id: str, body: OfferOutcome, request: Request,
                      principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        return change_offer(request, principal, offer_id, body.status)

    @app.post("/applications/{application_id}/tasks", status_code=201)
    def create_task(application_id: str, body: TaskCreate, request: Request,
                    principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if not body.title.strip() or body.due_at.utcoffset() is None:
            raise HTTPException(422, "Provide a title and a due time with a time zone.")
        result = _tenant_store(request, principal).create_task(
            application_id, body.title.strip(), body.due_at.astimezone(timezone.utc), principal.subject)
        if result is None:
            raise HTTPException(404, "Application not found.")
        return result

    @app.get("/applications/{application_id}/tasks")
    def list_tasks(application_id: str, request: Request,
                   principal: Principal = Depends(require_tenant_recruiter)) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_tasks(application_id)

    @app.post("/tasks/{task_id}/status")
    def finish_task(task_id: str, body: TaskDecision, request: Request,
                    principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        try:
            result = _tenant_store(request, principal).finish_task(task_id, body.status, principal.subject)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Task not found.")
        return result

    @app.post("/applications/{application_id}/interviews", status_code=201)
    def schedule_interview(application_id: str, body: InterviewCreate, request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if not body.interviewer.strip() or body.starts_at.utcoffset() is None or body.ends_at.utcoffset() is None:
            raise HTTPException(422, "Provide an interviewer and times with time zones.")
        if body.ends_at <= body.starts_at:
            raise HTTPException(422, "The interview must end after it starts.")
        criteria = [item.strip() for item in body.criteria]
        if any(not item or len(item) > 100 for item in criteria) or len(set(criteria)) != len(criteria):
            raise HTTPException(422, "Provide unique criterion names of 1 to 100 characters.")
        try:
            result = _tenant_store(request, principal).schedule_interview(
                application_id, body.interviewer.strip(), body.starts_at.astimezone(timezone.utc),
                body.ends_at.astimezone(timezone.utc), criteria, principal.subject,
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Application not found.")
        return result

    @app.get("/applications/{application_id}/interviews")
    def list_interviews(application_id: str, request: Request,
                        principal: Principal = Depends(require_tenant_recruiter)) -> list[dict[str, Any]]:
        return _tenant_store(request, principal).list_interviews(application_id)

    @app.post("/interviews/{interview_id}/cancel")
    def cancel_interview(interview_id: str, request: Request,
                         principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        try:
            result = _tenant_store(request, principal).cancel_interview(interview_id, principal.subject)
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Interview not found.")
        autopilot.announce_change(_tenant_store(request, principal), interview_id, principal.subject, "cancelled")
        return result

    @app.post("/interviews/{interview_id}/reschedule")
    def reschedule_interview(interview_id: str, body: InterviewReschedule, request: Request,
                             principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if body.starts_at.utcoffset() is None or body.ends_at.utcoffset() is None:
            raise HTTPException(422, "Provide times with time zones.")
        if body.ends_at <= body.starts_at:
            raise HTTPException(422, "The interview must end after it starts.")
        try:
            result = _tenant_store(request, principal).reschedule_interview(
                interview_id, body.starts_at.astimezone(timezone.utc),
                body.ends_at.astimezone(timezone.utc), principal.subject,
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Interview not found.")
        autopilot.announce_change(_tenant_store(request, principal), interview_id, principal.subject, "moved")
        return result

    @app.get("/interviews/{interview_id}/calendar")
    def interview_calendar(interview_id: str, request: Request,
                           principal: Principal = Depends(require_tenant_recruiter)) -> Response:
        interview = _tenant_store(request, principal).get_interview(interview_id)
        if interview is None:
            raise HTTPException(404, "Interview not found.")
        def calendar_time(value: str) -> str:
            moment = datetime.fromisoformat(value)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        status = "CANCELLED" if interview["status"] == "cancelled" else "CONFIRMED"
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//RecruitRAG//Interviews//EN", "BEGIN:VEVENT",
                 f"UID:{interview['interview_id']}@recruitrag", f"DTSTAMP:{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
                 f"DTSTART:{calendar_time(interview['starts_at'])}", f"DTEND:{calendar_time(interview['ends_at'])}",
                 "SUMMARY:Recruiting interview", f"STATUS:{status}", "END:VEVENT", "END:VCALENDAR", ""]
        return Response("\r\n".join(lines), media_type="text/calendar", headers={
            "Content-Disposition": 'attachment; filename="interview.ics"', "Cache-Control": "no-store"})

    @app.post("/interviews/{interview_id}/feedback", status_code=201)
    def record_feedback(interview_id: str, body: FeedbackCreate, request: Request,
                        principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        if not body.notes.strip() or any(not key.strip() or len(key) > 100 or not 1 <= value <= 5
                                         for key, value in body.ratings.items()):
            raise HTTPException(422, "Provide notes and ratings from 1 to 5 for named criteria.")
        try:
            result = _tenant_store(request, principal).record_interview_feedback(
                interview_id, body.ratings, body.notes.strip(), principal.subject, body.recommendation,
            )
        except RequisitionConflict as error:
            raise HTTPException(409, str(error)) from error
        if result is None:
            raise HTTPException(404, "Interview not found.")
        return result

    @app.get("/interviews/{interview_id}/feedback")
    def get_feedback(interview_id: str, request: Request, response: Response,
                     principal: Principal = Depends(require_tenant_recruiter)) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        result = _tenant_store(request, principal).interview_feedback(interview_id)
        if result is None:
            raise HTTPException(404, "Interview feedback not found.")
        return result

    @app.post("/candidates/{candidate_id}/documents", status_code=201)
    def upload_candidate_document(
        candidate_id: str, request: Request, document: UploadFile = File(...),
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        filename = (document.filename or "document.txt").replace("\\", "/").split("/")[-1]
        data = document.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "The document exceeds the upload limit.")
        try:
            extracted = read_bytes(filename, data)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        if not extracted.strip() or len(extracted) > 200_000:
            raise HTTPException(422, "Extracted text must contain between 1 and 200,000 characters.")
        structured = extract_document(extracted)
        result = _tenant_store(request, principal).add_candidate_document(
            candidate_id, protect_payload({
                "filename": filename,
                "text": extracted,
                "structured": structured,
            }),
            protect_payload({"data": base64.b64encode(data).decode("ascii")}), principal.subject,
            skills=indexed_skill_mentions(extracted),
        )
        if result is None:
            raise HTTPException(404, "Candidate not found.")
        return result

    @app.get("/candidates/{candidate_id}/documents")
    def list_candidate_documents(
        candidate_id: str, request: Request, response: Response, limit: int = 50, offset: int = 0,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Use a limit of 1 to 100 and a nonnegative offset.")
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).candidate_documents(candidate_id, limit, offset)

    @app.get("/documents/{document_id}/extraction")
    def document_extraction(
        document_id: str, request: Request, response: Response,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        result = _tenant_store(request, principal).document_extraction(document_id)
        if result is None:
            raise HTTPException(404, "Document not found.")
        return result

    @app.post("/documents/{document_id}/extraction/review")
    def review_document_extraction(
        document_id: str, body: DocumentExtractionReview, request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        result = _tenant_store(request, principal).review_document_extraction(
            document_id,
            body.model_dump(),
            principal.subject,
        )
        if result is None:
            raise HTTPException(404, "Document not found.")
        return result

    @app.get("/candidates/{candidate_id}/documents/search")
    def search_candidate_documents(
        candidate_id: str, request: Request, response: Response, q: str, limit: int = 20,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> list[dict[str, Any]]:
        q = q.strip()
        if not 1 <= len(q) <= 200 or not 1 <= limit <= 100:
            raise HTTPException(422, "Use a query of 1 to 200 characters and a limit of 1 to 100.")
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).search_candidate_documents(candidate_id, q, limit)

    @app.get("/documents/by-skill")
    def search_documents_by_skill(
        request: Request, response: Response, skill: str, limit: int = 50, offset: int = 0,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> list[dict[str, Any]]:
        canonical = next((name for name in TAXONOMY if name.casefold() == skill.strip().casefold()), None)
        if canonical is None or not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Use a canonical skill, a limit of 1 to 100 and a nonnegative offset.")
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).search_documents_by_skill(canonical, limit, offset)

    @app.get("/documents/{document_id}/download")
    def download_document(
        document_id: str, request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> Response:
        original = _tenant_store(request, principal).document_original(document_id, principal.subject)
        if original is None:
            raise HTTPException(404, "Document not found.")
        data = base64.b64decode(unprotect_payload(original)["data"])
        return Response(data, media_type="application/octet-stream", headers={
            "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="document"',
        })

    @app.post("/documents/preview")
    def preview_documents(
        response: Response,
        documents: list[UploadFile] = File(...),
        query: str = Form("", max_length=200),
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        if not documents or len(documents) > MAX_FILES:
            raise HTTPException(400, f"Upload between 1 and {MAX_FILES} documents.")
        terms = set(re.findall(r"\w+", query.casefold()))
        results = []
        total_bytes = 0
        for position, upload in enumerate(documents, 1):
            data = upload.file.read(MAX_UPLOAD_BYTES + 1)
            total_bytes += len(data)
            if len(data) > MAX_UPLOAD_BYTES or total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                raise HTTPException(413, "The document upload exceeds the size limit.")
            filename = (upload.filename or f"document_{position}.txt").replace("\\", "/").split("/")[-1]
            try:
                content = read_bytes(filename, data)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            passages = [line.strip() for line in content.splitlines() if line.strip()]
            matches = []
            for line in passages:
                words = set(re.findall(r"\w+", line.casefold()))
                score = len(terms & words)
                if not terms or score:
                    matches.append((score, line[:500]))
            matches.sort(key=lambda match: match[0], reverse=True)
            results.append({"document": filename, "character_count": len(content),
                            "match_count": len(matches), "passages": [line for _, line in matches[:5]]})
        return {"documents": results}

    @app.post("/screen")
    def screen_endpoint(
        request: Request,
        job_description: str = Form(..., description="Job description text"),
        resumes: list[UploadFile] = File(..., description="Resumes: pdf, docx, txt or md"),
        blind: bool = Form(True),
        offline: bool = Form(True),
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        if not job_description.strip():
            raise HTTPException(400, "A job description is required.")
        if len(job_description) > MAX_JOB_DESCRIPTION_CHARS:
            raise HTTPException(413, "The job description exceeds the 50,000-character limit.")
        if not resumes:
            raise HTTPException(400, "Upload at least one resume.")
        if len(resumes) > MAX_FILES:
            raise HTTPException(413, f"At most {MAX_FILES} resumes are allowed per screening run.")
        if production and not blind:
            raise HTTPException(400, "Blind screening is required in production.")
        retention_days = int(os.getenv("RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS)))
        if retention_days < 1 or retention_days > 3_650:
            raise HTTPException(500, "RETENTION_DAYS must be between 1 and 3650.")

        external_ai_enabled = os.getenv("ALLOW_EXTERNAL_AI", "false").strip().lower() in {"1", "true", "yes"}
        if not offline and not external_ai_enabled:
            raise HTTPException(403, "External AI processing is disabled by the organization administrator.")

        docs: dict[str, str] = {}
        total_bytes = 0
        for position, upload in enumerate(resumes, 1):
            data = upload.file.read(MAX_UPLOAD_BYTES + 1)
            total_bytes += len(data)
            if len(data) > MAX_UPLOAD_BYTES:
                limit_mb = MAX_UPLOAD_BYTES // 1024 // 1024
                raise HTTPException(413, f"{upload.filename or 'Resume'} exceeds the {limit_mb} MB file limit.")
            if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                limit_mb = MAX_TOTAL_UPLOAD_BYTES // 1024 // 1024
                raise HTTPException(413, f"The total upload exceeds the {limit_mb} MB request limit.")
            name = _safe_upload_name(upload.filename, position)
            if name in docs:
                name = f"{name}_{position}"
            try:
                docs[name] = read_bytes(upload.filename or f"resume_{position}.txt", data)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            if not docs[name].strip():
                # Scoring an image-only scan would rank the applicant last for no reason.
                raise HTTPException(422, f"No readable text was found in {upload.filename or name}. "
                                         "Scanned images need a text-based copy.")

        llm = None if offline else get_llm()
        try:
            result = screen(job_description, docs, backend="tfidf" if offline else None, llm=llm, blind=blind)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

        run_id = uuid.uuid4().hex
        public_result = _public_result(result)
        redacted_documents = {candidate_id: candidate.text for candidate_id, candidate in result.candidates.items()}
        identities = {candidate_id: candidate.contact for candidate_id, candidate in result.candidates.items()}
        protected_payload = protect_payload(
            {
                "job_description": job_description,
                "redacted_documents": redacted_documents,
                "requirements": _requirements_data(result),
                "min_years": result.min_years,
                "result": public_result,
                "identities": identities,
                "conversation": [],
            }
        )
        _tenant_store(request, principal).create_run(
            run_id=run_id,
            actor_sub=principal.subject,
            job_title=result.job_title,
            backend=result.backend,
            blind=result.blind,
            external_ai=not offline and llm is not None,
            candidate_count=len(redacted_documents),
            payload_encrypted=protected_payload,
            retention_days=retention_days,
        )
        return {"session_id": run_id, **public_result}

    @app.get("/runs/{run_id}/identities")
    def get_identities(
        run_id: str,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        tenant_store = _tenant_store(request, principal)
        run = tenant_store.get_run(run_id, principal.subject)
        if run is None:
            raise HTTPException(404, "Screening run not found or expired.")
        try:
            payload = _unprotect_run(run)
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, str(error)) from error
        if not tenant_store.record_identity_reveal(run_id, principal.subject):
            raise HTTPException(404, "Screening run not found or expired.")
        return {"available": True, "identities": payload["identities"]}

    @app.post("/chat")
    def chat(
        req: ChatRequest,
        request: Request,
        principal: Principal = Depends(require_tenant_recruiter),
    ) -> dict[str, str]:
        tenant_store = _tenant_store(request, principal)
        run = tenant_store.get_run(req.session_id, principal.subject)
        if run is None:
            raise HTTPException(404, "Screening run not found or expired.")

        payload = _unprotect_run(run)
        requirements = [Requirement(**item) for item in payload["requirements"]]
        result = screen(
            payload["job_description"],
            payload["redacted_documents"],
            backend=run["backend"],
            llm=None,
            blind=False,
            requirements_override=requirements,
            min_years_override=payload["min_years"],
        )
        llm = get_llm() if run["external_ai"] else None
        agent = RecruiterAgent(result, llm=llm)
        if llm is not None:
            agent.history.extend(payload["conversation"])
        answer = agent.ask(req.question)
        if llm is not None:
            if not tenant_store.save_conversation(
                req.session_id, principal.subject, agent.history[1:], set(payload["redacted_documents"]),
            ):
                raise HTTPException(404, "Screening run was changed, deleted or has expired. Ask again.")
        return {"answer": answer}

    @app.get("/admin/audit")
    def audit_events(
        request: Request,
        response: Response,
        limit: int = 100,
        principal: Principal = Depends(require_tenant_admin),
    ) -> list[dict[str, Any]]:
        response.headers["Cache-Control"] = "no-store"
        return _tenant_store(request, principal).list_audit_events(limit)

    return app


def _unprotect_run(run: dict[str, Any]) -> dict[str, Any]:
    try:
        return unprotect_payload(run["payload_encrypted"])
    except (RuntimeError, ValueError) as error:
        raise HTTPException(503, str(error)) from error


app = create_app()
