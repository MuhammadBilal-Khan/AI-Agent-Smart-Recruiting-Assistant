"""Move applications from resume to booked interview without manual work.

    application -> assess (name hidden) -> strong: advance + booking invitation
                                        -> unclear or weak: queued for a person

Autopilot never rejects anyone. A weak match is only a recommendation until a
recruiter confirms it, and anything that cannot be scored goes to a person.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import uuid
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update

from . import mailer
from .calendar_invite import interview_invite
from .mailer import email_configured
from .pipeline import screen
from .privacy import protect_payload, redact, unprotect_payload
from .scoring import YEARS_ONLY
from .storage import (
    Application, ApplicationAssessment, AuditEvent, AutopilotSettings, BackgroundJob, BookingLink,
    CandidateCommunication, CandidateDocument, CandidateRecord, Interview, InterviewFeedback, Offer, Requisition, RequisitionConflict,
    RunStore, Tenant, WorkflowDefinition,
)

ACTOR = "system:autopilot"
BOOKING_DAYS = 14
SLOTS_SHOWN = 40
DEFAULTS: dict[str, Any] = {
    "enabled": False, "advance_score": 70, "decline_score": 40, "interviewer": "", "timezone": "UTC",
    "weekdays": [0, 1, 2, 3, 4], "start_hour": 9, "end_hour": 17, "duration_minutes": 45,
    "interviewer_email": "", "meeting_link": "",
}


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


# ---- settings -------------------------------------------------------------

def _settings_dict(row: AutopilotSettings | None) -> dict[str, Any]:
    return dict(DEFAULTS) if row is None else {key: getattr(row, key) for key in DEFAULTS}


def get_settings(store: RunStore, requisition_id: str) -> dict[str, Any] | None:
    with store._sessions() as session:
        if session.scalar(select(Requisition.requisition_id).where(
            Requisition.tenant_id == store.organization_id, Requisition.requisition_id == requisition_id)) is None:
            return None
        return _settings_dict(_settings_row(store, session, requisition_id))


def _settings_row(store: RunStore, session, requisition_id: str, lock: bool = False) -> AutopilotSettings | None:
    query = select(AutopilotSettings).where(
        AutopilotSettings.tenant_id == store.organization_id, AutopilotSettings.requisition_id == requisition_id)
    return session.scalar(query.with_for_update() if lock else query)


def save_settings(store: RunStore, requisition_id: str, values: dict[str, Any], actor: str) -> dict[str, Any] | None:
    with store._sessions.begin() as session:
        if session.scalar(select(Requisition.requisition_id).where(
            Requisition.tenant_id == store.organization_id, Requisition.requisition_id == requisition_id)) is None:
            return None
        row = _settings_row(store, session, requisition_id, lock=True)
        if row is None:
            row = AutopilotSettings(requisition_id=requisition_id, tenant_id=store.organization_id)
            session.add(row)
        for key in DEFAULTS:
            setattr(row, key, values[key])
        row.updated_at = datetime.now(timezone.utc)
        store._add_event(session, actor, "autopilot.updated", None, {
            "requisition_id": requisition_id, "enabled": row.enabled,
            "advance_score": row.advance_score, "decline_score": row.decline_score,
        })
        return _settings_dict(row)


# ---- assessment -----------------------------------------------------------

def assess(store: RunStore, application_id: str) -> str | None:
    """Score one application and act on it. Safe to repeat, because jobs can be retried."""
    with store._sessions() as session:
        found = session.execute(
            select(Application, Requisition, CandidateRecord)
            .join(Requisition, (Requisition.tenant_id == Application.tenant_id)
                  & (Requisition.requisition_id == Application.requisition_id))
            .join(CandidateRecord, (CandidateRecord.tenant_id == Application.tenant_id)
                  & (CandidateRecord.candidate_id == Application.candidate_id))
            .where(Application.tenant_id == store.organization_id, Application.application_id == application_id,
                   CandidateRecord.deleted_at.is_(None))
        ).first()
        if found is None:
            return None
        application, requisition, candidate = found
        document = session.scalar(select(CandidateDocument).where(
            CandidateDocument.tenant_id == store.organization_id,
            CandidateDocument.candidate_id == application.candidate_id,
        ).order_by(CandidateDocument.created_at.desc()).limit(1))
        settings = _settings_dict(_settings_row(store, session, application.requisition_id))
        name = str(unprotect_payload(candidate.identity_encrypted).get("name") or "")
        text = str(unprotect_payload(document.content_encrypted).get("text", "")) if document else ""
        job_text = f"{requisition.title}\n{requisition.description}"

    score, details = _score(job_text, redact(text, name)) if text.strip() else (
        None, {"summary": "No resume is attached, so there is nothing to score."})
    recommendation = "review" if score is None else (
        "advance" if score >= settings["advance_score"] else "decline" if score < settings["decline_score"] else "review")

    with store._sessions.begin() as session:
        if not store._application_accepts_records(session, application_id):
            return None  # erased while it was being scored
        row = session.get(ApplicationAssessment, application_id)
        if row is None:
            _add_message(
                store, session, application_id, ACTOR, "We received your application for {role}",
                "Hello {name},\n\nThank you for applying for {role} at {organization}. We have your application.\n\n"
                "Software compares your resume with the requirements for the role, without seeing your name. "
                "A person makes any decision not to go ahead.\n\nWe will be in touch.\n\n{organization}",
                key=f"received:{application_id}")
            row = ApplicationAssessment(application_id=application_id, tenant_id=store.organization_id)
            session.add(row)
        if row.outcome in {"advanced", "reviewed"}:
            pass  # a decision was already made; only refresh the evidence
        else:
            row.outcome = "waiting"
        row.score, row.recommendation = score, recommendation
        row.details_encrypted, row.created_at = protect_payload(details), datetime.now(timezone.utc)
        application = _application(store, session, application_id)
        # Only from the first stage: a retried job must not move someone forward twice.
        waiting = (row.outcome == "waiting" and application.status == "active"
                   and application.stage_key == store._application_stages(session, application.requisition_id)[0])
        store._add_event(session, ACTOR, "autopilot.assessed", None, {
            "application_id": application_id, "score": score, "recommendation": recommendation})
    if settings["enabled"] and recommendation == "advance" and waiting:
        try:
            advance(store, application_id, ACTOR, automatic=True)
        except RequisitionConflict:
            pass  # the workflow does not allow it, so it stays queued for a person
    return recommendation


def _score(job_text: str, resume: str) -> tuple[int | None, dict[str, Any]]:
    try:
        result = screen(job_text, {"candidate": resume})
    except ValueError as error:
        return None, {"summary": str(error)}
    score = result.scores[0]
    candidate = next(iter(result.candidates.values()))
    return round(score.total * 100), {
        "summary": score.summary, "strengths": score.strengths, "gaps": score.gaps,
        "years_experience": score.years_experience, "skills": candidate.skills,
        "missing_skills": score.missing_must_skills,
        "matches": [
            {"requirement": match.requirement, "kind": match.kind, "score": round(match.score * 100),
             "evidence": re.sub(r"^(?:\[[a-z ]+\]\s*)+", "", match.evidence), "missing": match.skills_missing}
            for match in score.matches
        ],
    }


# ---- decisions ------------------------------------------------------------

def _next_stage(store: RunStore, session, application: Application, target: str | None = None) -> str:
    """The following active stage, or ``target`` when the workflow has it."""
    stages = store._application_stages(session, application.requisition_id)
    if target:
        return target if target in stages else application.stage_key
    closed = {stage["key"] for stage in _workflow_stages(store, session, application) if stage.get("outcome", "active") != "active"}
    later = [key for key in stages[stages.index(application.stage_key) + 1:] if key not in closed]
    return later[0] if later else application.stage_key


def _workflow_stages(store: RunStore, session, application: Application) -> list[dict[str, Any]]:
    definition = session.scalar(
        select(WorkflowDefinition.definition)
        .join(Requisition, (Requisition.tenant_id == WorkflowDefinition.tenant_id)
              & (Requisition.workflow_id == WorkflowDefinition.workflow_id))
        .where(Requisition.tenant_id == store.organization_id,
               Requisition.requisition_id == application.requisition_id))
    return definition["stages"] if definition else []


def _closing_stage(store: RunStore, session, application: Application, outcome: str) -> str:
    """The workflow's stage for this outcome, or the current one when it has none."""
    return next((stage["key"] for stage in _workflow_stages(store, session, application)
                 if stage.get("outcome") == outcome), application.stage_key)


def _application(store: RunStore, session, application_id: str) -> Application | None:
    return session.scalar(select(Application).where(
        Application.tenant_id == store.organization_id, Application.application_id == application_id))


def advance(store: RunStore, application_id: str, actor: str, *, automatic: bool = False) -> bool:
    """Move to the next stage and invite the candidate to pick an interview time."""
    with store._sessions() as session:
        application = _application(store, session, application_id)
        if application is None:
            return False
        stage = _next_stage(store, session, application)
    if store.transition_application(application_id, stage_key=stage, status="active",
                                    reason="Met the autopilot score" if automatic else None, actor_sub=actor) is None:
        return False
    _finish(store, application_id, "advanced" if automatic else "reviewed", None if automatic else actor)
    invite(store, application_id, actor)
    return True


def decline(store: RunStore, application_id: str, actor: str, reason: str | None) -> bool:
    """Close an application. Only ever called for a person's decision."""
    with store._sessions() as session:
        application = _application(store, session, application_id)
        if application is None:
            return False
        stage = _closing_stage(store, session, application, "rejected")
    if store.transition_application(application_id, stage_key=stage, status="rejected",
                                    reason=reason, actor_sub=actor) is None:
        return False
    _finish(store, application_id, "reviewed", actor)
    with store._sessions.begin() as session:
        for interview in session.scalars(select(Interview).where(
            Interview.tenant_id == store.organization_id, Interview.application_id == application_id,
            Interview.status == "scheduled", Interview.starts_at > datetime.now(timezone.utc))):
            interview.status = "cancelled"
            store._add_event(session, actor, "interview.cancelled", None, {"interview_id": interview.interview_id})
            _tell_interviewer(store, session, interview, actor, "cancelled")
        session.execute(update(Offer).where(
            Offer.tenant_id == store.organization_id, Offer.application_id == application_id,
            Offer.status.in_(("draft", "approved")),
        ).values(status="withdrawn", updated_at=datetime.now(timezone.utc)))
    _message(store, application_id, actor, "Your application for {role}",
             "Hello {name},\n\nThank you for applying for {role} at {organization} and for the time you put into it. "
             "We will not be moving forward with your application for this role.\n\n"
             "We wish you well in your search.\n\n{organization}")
    return True


def _finish(store: RunStore, application_id: str, outcome: str, reviewer: str | None) -> None:
    with store._sessions.begin() as session:
        session.execute(update(ApplicationAssessment).where(
            ApplicationAssessment.tenant_id == store.organization_id,
            ApplicationAssessment.application_id == application_id,
        ).values(outcome=outcome, reviewed_by=reviewer,
                 reviewed_at=datetime.now(timezone.utc) if reviewer else None))


# ---- messages -------------------------------------------------------------

def web_url(path: str) -> str:
    return f"{os.getenv('RECRUITRAG_WEB_URL', 'http://localhost:3000').strip().rstrip('/')}/{path}"


def _message(store: RunStore, application_id: str, actor: str, subject: str, body: str, **extra: str) -> None:
    with store._sessions.begin() as session:
        if store._application_accepts_records(session, application_id):
            _add_message(store, session, application_id, actor, subject, body, **extra)


def _add_message(store: RunStore, session, application_id: str, actor: str, subject: str, body: str, *,
                 key: str | None = None, recipient: str | None = None, interview_id: str | None = None,
                 **extra: str) -> None:
    """Write a message; it is emailed when SMTP is configured and otherwise waits as a draft.

    A ``key`` makes it one of a kind, so a retried job cannot write it twice.
    """
    message_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{store.organization_id}:{key}").hex if key else uuid.uuid4().hex
    if key and session.get(CandidateCommunication, message_id):
        return
    role, organization, encrypted = session.execute(
        select(Requisition.title, Tenant.display_name, CandidateRecord.identity_encrypted)
        .join(Application, (Application.tenant_id == Requisition.tenant_id)
              & (Application.requisition_id == Requisition.requisition_id))
        .join(CandidateRecord, (CandidateRecord.tenant_id == Application.tenant_id)
              & (CandidateRecord.candidate_id == Application.candidate_id))
        .join(Tenant, Tenant.tenant_id == Application.tenant_id)
        .where(Application.tenant_id == store.organization_id, Application.application_id == application_id)
    ).one()
    full_name = str(unprotect_payload(encrypted).get("name") or "").strip()
    values = {"role": role, "organization": organization, "candidate": full_name or "The candidate",
              "name": (full_name or "there").split()[0], **extra}
    row = CandidateCommunication(
        communication_id=message_id, tenant_id=store.organization_id, application_id=application_id,
        channel="email", subject=" ".join(subject.format(**values).split())[:200],
        body_encrypted=protect_payload({"body": body.format(**values)}), status="draft",
        created_by=actor, created_at=datetime.now(timezone.utc), interview_id=interview_id,
        recipient_encrypted=protect_payload({"email": recipient}) if recipient else None)
    session.add(row)
    store._add_event(session, actor, "communication.draft_created", None, {
        "communication_id": row.communication_id, "application_id": application_id, "channel": "email"})
    if email_configured():
        _queue_email(store, session, row)


def _queue_email(store: RunStore, session, row: CandidateCommunication) -> None:
    now = datetime.now(timezone.utc)
    row.status = "queued"
    session.add(BackgroundJob(
        job_id=uuid.uuid4().hex, tenant_id=store.organization_id, dedup_key=f"email:{row.communication_id}",
        kind="send_email", status="queued", available_at=now, attempts=0, created_at=now,
        payload={"communication_id": row.communication_id}))


def queue_email(store: RunStore, communication_id: str, actor: str) -> bool | None:
    with store._sessions.begin() as session:
        row = session.scalar(select(CandidateCommunication).where(
            CandidateCommunication.tenant_id == store.organization_id,
            CandidateCommunication.communication_id == communication_id).with_for_update())
        if row is None:
            return None
        if row.channel != "email" or row.status != "draft":
            return False
        _queue_email(store, session, row)
        store._add_event(session, actor, "communication.queued", None, {"communication_id": communication_id})
        return True


def send_email(store: RunStore, communication_id: str) -> None:
    with store._sessions() as session:
        found = session.execute(
            select(CandidateCommunication, CandidateRecord.identity_encrypted)
            .join(Application, (Application.tenant_id == CandidateCommunication.tenant_id)
                  & (Application.application_id == CandidateCommunication.application_id))
            .join(CandidateRecord, (CandidateRecord.tenant_id == Application.tenant_id)
                  & (CandidateRecord.candidate_id == Application.candidate_id))
            .where(CandidateCommunication.tenant_id == store.organization_id,
                   CandidateCommunication.communication_id == communication_id,
                   CandidateCommunication.status == "queued", CandidateRecord.deleted_at.is_(None))
        ).first()
        if found is None:
            return  # already sent, or the candidate was erased
        row, identity = found
        message = EmailMessage()
        recipient = str(unprotect_payload(row.recipient_encrypted or identity)["email"])
        message["From"], message["To"] = os.environ["SMTP_FROM"], recipient
        message["Subject"], message["Message-ID"] = row.subject, f"<{communication_id}@{mailer.sender_address().rpartition('@')[2]}>"
        message.set_content(str(unprotect_payload(row.body_encrypted)["body"]))
        interview = session.scalar(select(Interview).where(
            Interview.tenant_id == store.organization_id,
            Interview.interview_id == row.interview_id)) if row.interview_id else None
        if interview is not None:
            method, invite_file = interview_invite(
                uid=interview.interview_id, starts_at=interview.starts_at, ends_at=interview.ends_at,
                title=row.subject, location=interview.meeting_link or "",
                organizer=mailer.sender_address(), attendee=recipient,
                cancelled=interview.status == "cancelled", sequence=int(_utc(row.created_at).timestamp()))
            message.add_alternative(invite_file, subtype="calendar", params={"method": method})
    mailer.deliver(message)
    with store._sessions.begin() as session:
        session.execute(update(CandidateCommunication).where(
            CandidateCommunication.tenant_id == store.organization_id,
            CandidateCommunication.communication_id == communication_id,
        ).values(status="sent", sent_at=datetime.now(timezone.utc)))
        store._add_event(session, ACTOR, "communication.sent", None, {"communication_id": communication_id})


# ---- interview booking ----------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def invite(store: RunStore, application_id: str, actor: str) -> None:
    """Send one booking link per application, once an interviewer is set."""
    token, now = secrets.token_urlsafe(32), datetime.now(timezone.utc)
    with store._sessions.begin() as session:
        if not store._application_accepts_records(session, application_id):
            return
        application = _application(store, session, application_id)
        settings = _settings_dict(_settings_row(store, session, application.requisition_id))
        if not settings["interviewer"] or session.scalar(select(BookingLink.token_hash).where(
            BookingLink.tenant_id == store.organization_id, BookingLink.application_id == application_id)):
            return
        session.add(BookingLink(token_hash=_token_hash(token), tenant_id=store.organization_id,
                                application_id=application_id, created_at=now,
                                expires_at=now + timedelta(days=BOOKING_DAYS)))
        store._add_event(session, actor, "booking.invited", None, {"application_id": application_id})
    _message(store, application_id, actor, "Choose a time for your {role} interview",
             "Hello {name},\n\nThank you for applying for {role} at {organization}. We would like to meet you.\n\n"
             "Pick a time that suits you:\n{link}\n\nThe link is private to you and works for "
             f"{BOOKING_DAYS} days.\n\n{{organization}}",
             link=web_url(f"book/{store.organization_id}/{token}"))


def open_slots(settings: dict[str, Any], busy: list[tuple[datetime, datetime]], now: datetime) -> list[datetime]:
    """Free interview starts, from tomorrow, inside the interviewer's hours."""
    zone, length = ZoneInfo(settings["timezone"]), timedelta(minutes=settings["duration_minutes"])
    today, slots = now.astimezone(zone).date(), []
    for offset in range(1, BOOKING_DAYS + 1):
        day = today + timedelta(days=offset)
        if day.weekday() not in settings["weekdays"]:
            continue
        # Steps are taken in UTC, so a clock change cannot create a time that does not exist.
        start = datetime.combine(day, time(settings["start_hour"]), zone).astimezone(timezone.utc)
        midnight = datetime.combine(day, time(0), zone)
        closing = (midnight + timedelta(hours=settings["end_hour"])).astimezone(timezone.utc)
        while start + length <= closing:
            if not any(start < end and start + length > begin for begin, end in busy):
                slots.append(start)
            start += length
    return slots


def _booking(store: RunStore, session, token: str, lock: bool = False):
    query = (
        select(BookingLink, Application, Requisition, Tenant.display_name)
        .join(Application, (Application.tenant_id == BookingLink.tenant_id)
              & (Application.application_id == BookingLink.application_id))
        .join(Requisition, (Requisition.tenant_id == Application.tenant_id)
              & (Requisition.requisition_id == Application.requisition_id))
        .join(Tenant, Tenant.tenant_id == BookingLink.tenant_id)
        .where(BookingLink.tenant_id == store.organization_id, BookingLink.token_hash == _token_hash(token),
               BookingLink.expires_at > datetime.now(timezone.utc), Application.status == "active"))
    return session.execute(query.with_for_update(of=BookingLink) if lock else query).first()


def _busy(store: RunStore, session, interviewer: str) -> list[tuple[datetime, datetime]]:
    return [(_utc(start), _utc(end)) for start, end in session.execute(
        select(Interview.starts_at, Interview.ends_at).where(
            Interview.tenant_id == store.organization_id, Interview.interviewer == interviewer,
            Interview.status == "scheduled"))]


def booking_details(store: RunStore, token: str) -> dict[str, Any] | None:
    with store._sessions() as session:
        found = _booking(store, session, token)
        if found is None:
            return None
        link, application, requisition, organization = found
        settings = _settings_dict(_settings_row(store, session, application.requisition_id))
        interview = _booked(store, session, link)
        now = datetime.now(timezone.utc)
        booked = interview.starts_at if interview else None
        can_change = interview is None or (interview.status == "scheduled" and _utc(interview.starts_at) > now)
        slots = open_slots(settings, _busy(store, session, settings["interviewer"]), now) if can_change else []
        return {"organization": organization, "role": requisition.title,
                "duration_minutes": settings["duration_minutes"], "timezone": settings["timezone"],
                "booked_at": _utc(booked).isoformat() if booked else None, "can_change": can_change,
                "meeting_link": (interview.meeting_link or "") if interview else "",
                "slots": [slot.isoformat() for slot in slots[:SLOTS_SHOWN]]}


def _booked(store: RunStore, session, link: BookingLink) -> Interview | None:
    """The interview made with this link, unless it was cancelled."""
    return session.scalar(select(Interview).where(
        Interview.tenant_id == store.organization_id, Interview.interview_id == link.interview_id,
        Interview.status != "cancelled")) if link.interview_id else None


def _criteria(store: RunStore, session, application_id: str) -> list[str]:
    """Rate what the job asks for, not a generic list."""
    row = session.scalar(select(ApplicationAssessment).where(
        ApplicationAssessment.tenant_id == store.organization_id,
        ApplicationAssessment.application_id == application_id))
    needed = [match["requirement"][:100].strip() for match in _details(row).get("matches", [])
              if match["kind"] == "must" and not YEARS_ONLY.fullmatch(match["requirement"])]
    return list(dict.fromkeys([*needed[:4], "Communication"])) if needed else ["Skills", "Experience", "Communication"]


def _when(interview: Interview, zone: str) -> str:
    local = _utc(interview.starts_at).astimezone(ZoneInfo(zone))
    return f"{local:%A} {local.day} {local:%B} at {local:%H:%M} ({zone})"


def _zone(store: RunStore, session, interview: Interview) -> str:
    application = _application(store, session, interview.application_id)
    return _settings_dict(_settings_row(store, session, application.requisition_id))["timezone"]


CANDIDATE_NOTES = {
    "booked": ("Your {role} interview is booked", "Your interview for {role} at {organization} is booked for {when}."),
    "moved": ("Your {role} interview has moved", "Your interview for {role} at {organization} has moved to {when}."),
    "cancelled": ("Your {role} interview is cancelled",
                  "Your interview for {role} at {organization}, planned for {when}, has been cancelled."),
    "reminder": ("Reminder: your {role} interview", "This is a reminder of your interview for {role} at {organization} on {when}."),
}
INTERVIEWER_NOTES = {
    "booked": ("Interview with {candidate} for {role}", "You are interviewing {candidate} for {role} on {when}."),
    "moved": ("Interview with {candidate} for {role} has moved",
              "Your interview with {candidate} for {role} has moved to {when}. Your scorecard link has not changed."),
    "cancelled": ("Interview with {candidate} for {role} is cancelled",
                  "Your interview with {candidate} for {role}, planned for {when}, has been cancelled."),
}


def _tell_candidate(store: RunStore, session, interview: Interview, actor: str, event: str,
                    key: str | None = None) -> None:
    subject, text = CANDIDATE_NOTES[event]
    join = "\n\nJoin here:\n{meeting}" if interview.meeting_link and event != "cancelled" else ""
    change = "\n\nTo change the time, use your booking link again." if event in {"booked", "moved"} else ""
    _add_message(store, session, interview.application_id, actor, subject,
                 "Hello {name},\n\n" + text + join + change + "\n\n{organization}", key=key,
                 interview_id=interview.interview_id, when=_when(interview, _zone(store, session, interview)),
                 meeting=interview.meeting_link or "")


def _tell_interviewer(store: RunStore, session, interview: Interview, actor: str, event: str,
                      scorecard: str = "") -> None:
    if not interview.interviewer_email:
        return
    subject, text = INTERVIEWER_NOTES[event]
    join = "\n\nJoin here:\n{meeting}" if interview.meeting_link and event != "cancelled" else ""
    card = ("\n\nSuggested questions and your scorecard are here:\n{scorecard}\n\n"
            "Please fill it in after the interview. It takes about two minutes.") if scorecard else ""
    _add_message(store, session, interview.application_id, actor, subject,
                 "Hello {interviewer},\n\n" + text + join + card + "\n\n{organization}",
                 recipient=interview.interviewer_email, interview_id=interview.interview_id,
                 interviewer=interview.interviewer, when=_when(interview, _zone(store, session, interview)),
                 meeting=interview.meeting_link or "", scorecard=scorecard)


def announce_change(store: RunStore, interview_id: str, actor: str, event: str) -> None:
    """After a recruiter moves or cancels an interview, tell the people who were invited to it."""
    with store._sessions.begin() as session:
        interview = session.scalar(select(Interview).where(
            Interview.tenant_id == store.organization_id, Interview.interview_id == interview_id))
        invited = session.scalar(select(CandidateCommunication.communication_id).where(
            CandidateCommunication.tenant_id == store.organization_id,
            CandidateCommunication.interview_id == interview_id).limit(1))
        if interview is None or invited is None or not store._application_accepts_records(session, interview.application_id):
            return
        _tell_candidate(store, session, interview, actor, event)
        _tell_interviewer(store, session, interview, actor, event)
        if event == "moved":
            _queue_reminder(store, session, interview)


def _queue_reminder(store: RunStore, session, interview: Interview) -> None:
    now, starts_at = datetime.now(timezone.utc), _utc(interview.starts_at)
    due, key = starts_at - timedelta(hours=24), f"remind:{interview.interview_id}:{int(starts_at.timestamp())}"
    if due <= now or session.scalar(select(BackgroundJob.job_id).where(
            BackgroundJob.tenant_id == store.organization_id, BackgroundJob.dedup_key == key)):
        return
    session.add(BackgroundJob(
        job_id=uuid.uuid4().hex, tenant_id=store.organization_id, dedup_key=key, kind="interview_reminder",
        status="queued", available_at=due, attempts=0, created_at=now,
        payload={"interview_id": interview.interview_id, "starts_at": starts_at.isoformat()}))


def remind(store: RunStore, payload: dict[str, Any]) -> None:
    """Remind the candidate, unless the interview has since moved or been cancelled."""
    with store._sessions.begin() as session:
        interview = session.scalar(select(Interview).where(
            Interview.tenant_id == store.organization_id, Interview.interview_id == payload["interview_id"],
            Interview.status == "scheduled"))
        if (interview is None or _utc(interview.starts_at).isoformat() != payload["starts_at"]
                or _utc(interview.starts_at) <= datetime.now(timezone.utc)
                or not store._application_accepts_records(session, interview.application_id)):
            return
        _tell_candidate(store, session, interview, ACTOR, "reminder",
                        key=f"remind:{payload['interview_id']}:{payload['starts_at']}")


def book(store: RunStore, token: str, starts_at: datetime) -> str | None:
    """Reserve a slot, or move an existing booking to it. None when the link is not valid."""
    starts_at = _utc(starts_at)
    with store._sessions.begin() as session:
        found = _booking(store, session, token)
        if found is None:
            return None
        _, application, requisition, _ = found
        # One booking at a time per interviewer, across all their roles, so a slot is never taken twice.
        row = _settings_row(store, session, application.requisition_id)
        session.scalars(select(AutopilotSettings).where(
            AutopilotSettings.tenant_id == store.organization_id,
            AutopilotSettings.interviewer == (row.interviewer if row else ""),
        ).order_by(AutopilotSettings.requisition_id).with_for_update()).all()
        link = _booking(store, session, token, lock=True)[0]
        session.refresh(link)
        settings = _settings_dict(row)
        now = datetime.now(timezone.utc)
        interview = _booked(store, session, link)
        if interview is not None and (interview.status != "scheduled" or _utc(interview.starts_at) <= now):
            raise RequisitionConflict("This interview has already taken place.")
        if starts_at not in open_slots(settings, _busy(store, session, settings["interviewer"]), now):
            raise RequisitionConflict("That time has just been taken. Please choose another.")
        ends_at, moved, scorecard = starts_at + timedelta(minutes=settings["duration_minutes"]), interview is not None, ""
        if interview is not None:
            interview.starts_at, interview.ends_at = starts_at, ends_at
        else:
            card_token = secrets.token_urlsafe(32) if settings["interviewer_email"] else None
            interview = Interview(
                interview_id=uuid.uuid4().hex, tenant_id=store.organization_id,
                application_id=application.application_id, interviewer=settings["interviewer"],
                criteria=_criteria(store, session, application.application_id), starts_at=starts_at, ends_at=ends_at,
                status="scheduled", created_at=now, interviewer_email=settings["interviewer_email"] or None,
                meeting_link=settings["meeting_link"] or None,
                scorecard_token_hash=_token_hash(card_token) if card_token else None)
            session.add(interview)
            link.interview_id = interview.interview_id
            scorecard = web_url(f"scorecard/{store.organization_id}/{card_token}") if card_token else ""
        store._add_event(session, "public:booking", "interview.rescheduled" if moved else "interview.scheduled", None, {
            "interview_id": interview.interview_id, "application_id": application.application_id})
        session.flush()
        event = "moved" if moved else "booked"
        _tell_candidate(store, session, interview, ACTOR, event)
        _tell_interviewer(store, session, interview, ACTOR, event, scorecard)
        _queue_reminder(store, session, interview)
        application_id, stage = application.application_id, _next_stage(store, session, application, "interview")
        current = application.stage_key
    if stage != current:
        try:
            store.transition_application(application_id, stage_key=stage, status="active",
                                         reason="Interview booked", actor_sub=ACTOR)
        except RequisitionConflict:
            pass  # the interview stands even if the workflow needs a manual move
    return starts_at.isoformat()


# ---- workspace views ------------------------------------------------------

def board(store: RunStore, limit: int = 500) -> dict[str, Any]:
    """Everything the pipeline shows, without revealing who anyone is."""
    with store._sessions() as session:
        rows = session.execute(
            select(Application, Requisition.title, ApplicationAssessment)
            .join(Requisition, (Requisition.tenant_id == Application.tenant_id)
                  & (Requisition.requisition_id == Application.requisition_id))
            .join(CandidateRecord, (CandidateRecord.tenant_id == Application.tenant_id)
                  & (CandidateRecord.candidate_id == Application.candidate_id))
            .outerjoin(ApplicationAssessment, (ApplicationAssessment.tenant_id == Application.tenant_id)
                       & (ApplicationAssessment.application_id == Application.application_id))
            .where(Application.tenant_id == store.organization_id, CandidateRecord.deleted_at.is_(None))
            .order_by(Application.created_at.desc()).limit(limit)
        ).all()
        now = datetime.now(timezone.utc)
        interviews: dict[str, list[tuple[Interview, InterviewFeedback | None]]] = {}
        for interview, feedback in session.execute(
            select(Interview, InterviewFeedback)
            .outerjoin(InterviewFeedback, (InterviewFeedback.tenant_id == Interview.tenant_id)
                       & (InterviewFeedback.interview_id == Interview.interview_id))
            .where(Interview.tenant_id == store.organization_id, Interview.status != "cancelled")
            .order_by(Interview.starts_at)
        ):
            interviews.setdefault(interview.application_id, []).append((interview, feedback))
        offers = {offer.application_id: offer for offer in session.scalars(select(Offer).where(
            Offer.tenant_id == store.organization_id, Offer.status.in_(("approved", "accepted"))).order_by(Offer.created_at))}
        first_stage: dict[str, str] = {}
        cards = []
        for application, title, assessment in rows:
            details = _details(assessment)
            held = interviews.get(application.application_id, [])
            interview = next((item for item, _ in held if item.status == "scheduled" and _utc(item.ends_at) > now), None)
            overdue = next((item for item, _ in held if item.status == "scheduled" and _utc(item.ends_at) <= now), None)
            feedback = next((item for _, item in reversed(held) if item is not None), None)
            offer = offers.get(application.application_id)
            accepted = offer is not None and offer.status == "accepted"
            offer_open = offer is not None and not accepted and (offer.expires_at is None or _utc(offer.expires_at) > now)
            if application.requisition_id not in first_stage:
                first_stage[application.requisition_id] = store._application_stages(session, application.requisition_id)[0]
            # The one thing a person must do next, if anything.
            action = None if application.status != "active" else (
                "screen" if assessment and assessment.outcome == "waiting"
                and application.stage_key == first_stage[application.requisition_id]
                else "answer" if offer_open else "scorecard" if overdue
                else "decide" if feedback and interview is None and not accepted else None)
            ratings = list(feedback.ratings.values()) if feedback else []
            cards.append({
                "application_id": application.application_id, "candidate_id": application.candidate_id,
                "label": f"Candidate {application.candidate_id[:4].upper()}",
                "requisition_id": application.requisition_id, "role": title, "stage": application.stage_key,
                "status": application.status, "applied_at": _utc(application.created_at).isoformat(),
                "score": assessment.score if assessment else None,
                "recommendation": assessment.recommendation if assessment else None,
                "outcome": assessment.outcome if assessment else "pending",
                "summary": details.get("summary", ""), "skills": details.get("skills", []),
                "missing_skills": details.get("missing_skills", []),
                "years_experience": details.get("years_experience"),
                "strengths": details.get("strengths", [])[:2], "gaps": details.get("gaps", [])[:2],
                "interview_at": _utc(interview.starts_at).isoformat() if interview else None,
                "interviewer": interview.interviewer if interview else None,
                "next_action": action,
                "interview_id": (interview or overdue or (held[-1][0] if held else None)).interview_id if held else None,
                "rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
                "interviewer_says": feedback.recommendation if feedback else None,
            })
        return {"cards": cards, "truncated": len(rows) == limit}


def _details(assessment: ApplicationAssessment | None) -> dict[str, Any]:
    if assessment is None:
        return {}
    try:
        return unprotect_payload(assessment.details_encrypted)
    except (RuntimeError, ValueError):
        return {"summary": "The saved assessment could not be decrypted."}


def assessment(store: RunStore, application_id: str) -> dict[str, Any] | None:
    with store._sessions() as session:
        row = session.scalar(select(ApplicationAssessment).where(
            ApplicationAssessment.tenant_id == store.organization_id,
            ApplicationAssessment.application_id == application_id))
        return None if row is None else {
            **_details(row), "score": row.score, "recommendation": row.recommendation, "outcome": row.outcome,
            "assessed_at": _utc(row.created_at).isoformat(),
            "reviewed_at": _utc(row.reviewed_at).isoformat() if row.reviewed_at else None}


ACTIVITY = ("application.created", "autopilot.assessed", "application.stage_changed", "booking.invited",
            "interview.scheduled", "interview.rescheduled", "interview.feedback_recorded", "offer.sent",
            "offer.accepted", "offer.declined", "communication.sent", "autopilot.updated")


def activity(store: RunStore, limit: int = 40) -> dict[str, Any]:
    """Recent events in order, and what autopilot has handled in the last seven days."""
    since = datetime.now(timezone.utc) - timedelta(days=7)
    with store._sessions() as session:
        events = session.scalars(select(AuditEvent).where(
            AuditEvent.organization_id == store.organization_id, AuditEvent.event_type.in_(ACTIVITY),
        ).order_by(AuditEvent.occurred_at.desc()).limit(limit)).all()

        def count(event_type: str, *conditions) -> int:
            return session.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.organization_id == store.organization_id, AuditEvent.event_type == event_type,
                AuditEvent.occurred_at >= since, *conditions)) or 0

        return {
            "week": {
                "applications": count("application.created"),
                "assessed": session.scalar(select(func.count()).select_from(ApplicationAssessment).where(
                    ApplicationAssessment.tenant_id == store.organization_id,
                    ApplicationAssessment.created_at >= since)) or 0,
                # People, not moves: one person can change stage more than once.
                "advanced": session.scalar(select(func.count()).select_from(ApplicationAssessment).where(
                    ApplicationAssessment.tenant_id == store.organization_id,
                    ApplicationAssessment.outcome == "advanced", ApplicationAssessment.created_at >= since)) or 0,
                "interviews": count("interview.scheduled"),
                "hired": count("offer.accepted"),
            },
            "email_configured": email_configured(),
            "events": [{"type": event.event_type, "automatic": event.actor_sub.startswith("system:"),
                        "at": _utc(event.occurred_at).isoformat(), "details": event.details} for event in events],
        }
