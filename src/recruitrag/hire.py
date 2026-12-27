"""From a finished interview to an accepted offer.

The interviewer and the candidate each get a private link, so neither needs an
account. Only hashes of those links are stored. A person makes every offer.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from .autopilot import (
    _add_message, _application, _closing_stage, _details, _next_stage, _token_hash, _utc, web_url,
)
from .privacy import protect_payload, unprotect_payload
from .scoring import YEARS_ONLY
from .storage import (
    Application, ApplicationAssessment, CandidateRecord, Interview, Offer, Requisition, RequisitionConflict,
    RunStore, Tenant,
)

SCORECARD_DAYS = 30
OFFER_DAYS = 14


def _context(store: RunStore, session, application_id: str):
    """The role, organization and candidate name, unless the candidate was erased."""
    return session.execute(
        select(Requisition.title, Tenant.display_name, CandidateRecord.identity_encrypted, Application)
        .join(Application, (Application.tenant_id == Requisition.tenant_id)
              & (Application.requisition_id == Requisition.requisition_id))
        .join(CandidateRecord, (CandidateRecord.tenant_id == Application.tenant_id)
              & (CandidateRecord.candidate_id == Application.candidate_id))
        .join(Tenant, Tenant.tenant_id == Application.tenant_id)
        .where(Application.tenant_id == store.organization_id, Application.application_id == application_id,
               CandidateRecord.deleted_at.is_(None))
    ).first()


# ---- scorecards -----------------------------------------------------------

def _scorecard(store: RunStore, session, token: str) -> Interview | None:
    row = session.scalar(select(Interview).where(
        Interview.tenant_id == store.organization_id, Interview.scorecard_token_hash == _token_hash(token),
        Interview.status.in_(("scheduled", "completed"))))
    if row is None or _utc(row.ends_at) + timedelta(days=SCORECARD_DAYS) < datetime.now(timezone.utc):
        return None
    return row


def questions(details: dict[str, Any]) -> list[str]:
    """What to ask, starting with what the resume did not show."""
    asked: list[str] = []
    for match in sorted(details.get("matches", []), key=lambda item: item["score"]):
        if YEARS_ONLY.fullmatch(match["requirement"]):
            continue  # the dates already answer this
        if match["missing"]:
            asked.append(f"The resume does not mention {', '.join(match['missing'])}. Ask for a specific example of using it.")
        else:
            asked.append(f"Ask for a recent example that shows: {match['requirement']}")
    return asked[:5]


def scorecard_details(store: RunStore, token: str) -> dict[str, Any] | None:
    with store._sessions() as session:
        interview = _scorecard(store, session, token)
        context = _context(store, session, interview.application_id) if interview else None
        if context is None:
            return None
        role, organization, identity, _ = context
        assessment = session.scalar(select(ApplicationAssessment).where(
            ApplicationAssessment.tenant_id == store.organization_id,
            ApplicationAssessment.application_id == interview.application_id))
        return {
            "organization": organization, "role": role, "interviewer": interview.interviewer,
            "candidate": str(unprotect_payload(identity).get("name") or "Candidate"),
            "starts_at": _utc(interview.starts_at).isoformat(), "criteria": interview.criteria,
            "questions": questions(_details(assessment)), "submitted": interview.status == "completed",
        }


def submit_scorecard(store: RunStore, token: str, ratings: dict[str, int], notes: str,
                     recommendation: str) -> bool | None:
    with store._sessions() as session:
        interview = _scorecard(store, session, token)
        if interview is None or _context(store, session, interview.application_id) is None:
            return None
        interview_id = interview.interview_id
    return store.record_interview_feedback(
        interview_id, ratings, notes, "public:interviewer", recommendation) is not None


# ---- offers ---------------------------------------------------------------

def send_offer(store: RunStore, application_id: str, terms: str, actor: str) -> bool:
    """Approve an offer and send the candidate a private link to answer it."""
    token, now = secrets.token_urlsafe(32), datetime.now(timezone.utc)
    with store._sessions.begin() as session:
        if not store._application_accepts_records(session, application_id):
            return False
        application = _application(store, session, application_id)
        if application.status != "active":
            raise RequisitionConflict("Offers require an active application.")
        for offer in session.scalars(select(Offer).where(
            Offer.tenant_id == store.organization_id, Offer.application_id == application_id,
            Offer.status.in_(("draft", "approved"))).with_for_update()):
            if offer.expires_at is None or _utc(offer.expires_at) > now:
                raise RequisitionConflict("This candidate already has an open offer.")
            offer.status, offer.updated_at = "withdrawn", now
        offer = Offer(
            offer_id=uuid.uuid4().hex, tenant_id=store.organization_id, application_id=application_id,
            terms_encrypted=protect_payload({"terms": terms}), status="approved", created_by=actor,
            created_at=now, updated_at=now, token_hash=_token_hash(token), expires_at=now + timedelta(days=OFFER_DAYS))
        session.add(offer)
        store._add_event(session, actor, "offer.sent", None, {
            "offer_id": offer.offer_id, "application_id": application_id})
        _add_message(
            store, session, application_id, actor, "Your offer for {role} at {organization}",
            "Hello {name},\n\nWe would like to offer you the role of {role} at {organization}.\n\n"
            "Read the offer and give us your answer here:\n{link}\n\n"
            f"The link is private to you and works for {OFFER_DAYS} days.\n\n{{organization}}",
            link=web_url(f"offer/{store.organization_id}/{token}"))
        stage, current = _next_stage(store, session, application, "offer"), application.stage_key
    if stage != current:
        try:
            store.transition_application(application_id, stage_key=stage, status="active",
                                         reason="Offer sent", actor_sub=actor)
        except RequisitionConflict:
            pass  # the offer stands even if the workflow needs a manual move
    return True


def _offer(store: RunStore, session, token: str) -> Offer | None:
    row = session.scalar(select(Offer).where(
        Offer.tenant_id == store.organization_id, Offer.token_hash == _token_hash(token),
        Offer.status.in_(("approved", "accepted", "declined"))))
    if row is None or (row.status == "approved" and _utc(row.expires_at) < datetime.now(timezone.utc)):
        return None
    return row


def offer_details(store: RunStore, token: str) -> dict[str, Any] | None:
    with store._sessions() as session:
        offer = _offer(store, session, token)
        context = _context(store, session, offer.application_id) if offer else None
        if context is None or (offer.status == "approved" and context[3].status != "active"):
            return None
        role, organization, identity, _ = context
        return {
            "organization": organization, "role": role, "status": offer.status,
            "candidate": str(unprotect_payload(identity).get("name") or ""),
            "terms": str(unprotect_payload(offer.terms_encrypted)["terms"]),
            "expires_at": _utc(offer.expires_at).isoformat(),
        }


def answer_offer(store: RunStore, token: str, accept: bool) -> str | None:
    """Record the candidate's answer and close the application to match."""
    details = offer_details(store, token)
    if details is None:
        return None
    answer = "accepted" if accept else "declined"
    if details["status"] not in {"approved", answer}:
        raise RequisitionConflict(f"This offer was already {details['status']}.")
    with store._sessions() as session:
        offer = _offer(store, session, token)
        application = _application(store, session, offer.application_id)
        offer_id, application_id, open_ = offer.offer_id, offer.application_id, application.status == "active"
        status = "hired" if accept else "withdrawn"
        stage = _closing_stage(store, session, application, status)
    if details["status"] == "approved":
        store.update_offer(offer_id, answer, "public:candidate")
    if open_:  # also finishes an earlier answer that was interrupted here
        try:
            store.transition_application(application_id, stage_key=stage, status=status,
                                         reason=f"Candidate {answer} the offer", actor_sub="public:candidate")
        except RequisitionConflict:
            pass  # the answer is recorded; a person moves the application
    return answer
