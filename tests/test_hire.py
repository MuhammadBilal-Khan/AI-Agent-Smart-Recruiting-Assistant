"""From a booked interview to a hire, and what new organizations need to get started."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from recruitrag import autopilot, hire
from recruitrag.calendar_invite import interview_invite
from recruitrag.pipeline import screen
from recruitrag.storage import BackgroundJob, Interview, Offer, Requisition, RunStore, Tenant, TenantMembership
from recruitrag.worker import process_one
from test_autopilot import SETTINGS, STRONG, _apply, _booking_path, _card, _job, _link, http  # noqa: F401

FULL = {**SETTINGS, "interviewer_email": "sam@example.com", "meeting_link": "https://meet.example.com/room"}


def _booked(http, settings=FULL):
    _, slug = _job(http, settings)
    application = _apply(http, slug, STRONG)
    path = _booking_path(http, application)
    slots = http.get(path).json()["slots"]
    assert http.post(path, json={"starts_at": slots[0]}).status_code == 201
    return application, path, slots


def _finish_interview(http, application, recommendation="yes"):
    path = "/public/default/scorecard/" + _link(http, application, "scorecard")
    card = http.get(path).json()
    body = {"ratings": {name: 4 for name in card["criteria"]}, "notes": "Clear examples", "recommendation": recommendation}
    assert http.post(path, json=body).status_code == 204
    return path, card, body


def _subjects(http, application):
    return [message["subject"] for message in http.get(f"/applications/{application}/communications").json()]


def test_booked_candidate_is_interviewed_offered_and_hired(http):  # noqa: F811
    application, _, _ = _booked(http)
    path, card, body = _finish_interview(http, application)
    assert card["candidate"] == "Ada Example" and "Communication" in card["criteria"] and card["questions"]
    assert not any("years" in name for name in card["criteria"])
    assert http.post(path, json=body).status_code == 409  # one scorecard per interview
    assert http.get(path).json()["submitted"] is True
    row = _card(http, application)
    assert (row["next_action"], row["rating"], row["interviewer_says"]) == ("decide", 4.0, "yes")

    assert http.post(f"/applications/{application}/offer", json={"terms": "£60,000, starting 1 March"}).status_code == 204
    assert http.post(f"/applications/{application}/offer", json={"terms": "Another"}).status_code == 409
    row = _card(http, application)
    assert (row["stage"], row["next_action"]) == ("offer", "answer")
    offer = "/public/default/offer/" + _link(http, application, "offer")
    assert http.get(offer).json()["terms"] == "£60,000, starting 1 March"
    assert http.post(offer, json={"accept": True}).json() == {"status": "accepted"}
    assert http.post(offer, json={"accept": True}).json() == {"status": "accepted"}  # a repeat is harmless
    assert http.post(offer, json={"accept": False}).status_code == 409
    assert _card(http, application)["status"] == "hired"
    assert http.get("/autopilot/activity").json()["week"]["hired"] == 1


def test_candidate_can_decline_an_offer(http):  # noqa: F811
    application, _, _ = _booked(http)
    assert http.post(f"/applications/{application}/offer", json={"terms": "Terms"}).status_code == 204
    offer = "/public/default/offer/" + _link(http, application, "offer")
    assert http.post(offer, json={"accept": False}).json() == {"status": "declined"}
    assert _card(http, application)["status"] == "withdrawn"


def test_expired_or_withdrawn_offers_cannot_be_accepted(http):  # noqa: F811
    application, _, _ = _booked(http)
    http.post(f"/applications/{application}/offer", json={"terms": "Old terms"})
    offer = "/public/default/offer/" + _link(http, application, "offer")
    with http.store._sessions.begin() as session:
        session.scalar(select(Offer)).expires_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert http.post(offer, json={"accept": True}).status_code == 404
    assert http.post(f"/applications/{application}/offer", json={"terms": "New terms"}).status_code == 204
    assert http.post(f"/applications/{application}/decision", json={"decision": "decline"}).status_code == 204
    with http.store._sessions() as session:
        assert {row.status for row in session.scalars(select(Offer))} == {"withdrawn"}


def test_candidate_can_move_an_interview_and_everyone_is_told(http):  # noqa: F811
    application, path, slots = _booked(http)
    assert http.post(path, json={"starts_at": slots[2]}).status_code == 201
    assert _card(http, application)["interview_at"] == slots[2]
    with http.store._sessions() as session:
        assert len(session.scalars(select(Interview)).all()) == 1
    assert sum("moved" in subject for subject in _subjects(http, application)) == 2
    _finish_interview(http, application)  # the first scorecard link still works
    assert http.post(path, json={"starts_at": slots[0]}).status_code == 409  # already taken place


def test_declining_cancels_the_interview_and_tells_the_interviewer(http):  # noqa: F811
    application, path, _ = _booked(http)
    assert http.post(f"/applications/{application}/decision", json={"decision": "decline"}).status_code == 204
    with http.store._sessions() as session:
        assert session.scalar(select(Interview.status)) == "cancelled"
    assert any("cancelled" in subject for subject in _subjects(http, application))
    assert http.get(path).status_code == 404
    assert http.get("/public/default/scorecard/" + _link(http, application, "scorecard")).status_code == 404


def test_recruiter_changes_are_announced(http):  # noqa: F811
    application, _, _ = _booked(http)
    before = len(_subjects(http, application))
    interview = _card(http, application)["interview_id"]
    assert http.post(f"/interviews/{interview}/cancel").status_code == 200
    assert len(_subjects(http, application)) == before + 2


def test_interview_that_ended_without_a_scorecard_needs_attention(http):  # noqa: F811
    application, _, _ = _booked(http)
    with http.store._sessions.begin() as session:
        row = session.scalar(select(Interview))
        row.starts_at, row.ends_at = (datetime.now(timezone.utc) - timedelta(hours=hours) for hours in (3, 2))
    assert _card(http, application)["next_action"] == "scorecard"


def test_reminder_is_written_once_and_only_for_the_current_time(http):  # noqa: F811
    application, path, slots = _booked(http, {**FULL, "timezone": "UTC"})
    later = slots[-1]
    assert http.post(path, json={"starts_at": later}).status_code == 201
    with http.store._sessions() as session:
        jobs = {job.payload["starts_at"]: job.payload for job in session.scalars(
            select(BackgroundJob).where(BackgroundJob.kind == "interview_reminder"))}
    autopilot.remind(http.store, {"interview_id": jobs[later]["interview_id"], "starts_at": slots[0]})
    assert not any(subject.startswith("Reminder") for subject in _subjects(http, application))
    for _ in range(2):
        autopilot.remind(http.store, jobs[later])
    assert sum(subject.startswith("Reminder") for subject in _subjects(http, application)) == 1


def test_calendar_invitations_go_to_candidate_and_interviewer(http, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "Hiring <jobs@example.com>")
    smtp = MagicMock()
    monkeypatch.setattr("smtplib.SMTP", smtp)
    _booked(http)
    while process_one(http.store):
        pass
    sent = [call.args[0] for call in smtp.return_value.__enter__.return_value.send_message.call_args_list]
    invited = {message["To"]: message for message in sent if message.is_multipart()}
    assert set(invited) == {"ada@example.com", "sam@example.com"}
    part = next(p for p in invited["sam@example.com"].walk() if p.get_content_type() == "text/calendar")
    text = part.get_content().replace("\r\n ", "").replace("\n ", "")
    assert part.get_param("method") == "REQUEST" and "ORGANIZER:mailto:jobs@example.com" in text
    assert "LOCATION:https://meet.example.com/room" in text
    assert "scorecard" not in invited["ada@example.com"].as_string()


def test_calendar_text_cannot_add_fields():
    now = datetime(2026, 1, 5, 9, tzinfo=timezone.utc)
    method, text = interview_invite(uid="1", starts_at=now, ends_at=now, title="Role; a, b\r\nATTENDEE:x" + "é" * 80,
                                    location="", organizer="a@b.c", attendee="d@e.f", cancelled=True, sequence=2)
    assert method == "CANCEL" and "\r\nATTENDEE:x" not in text and "Role\\; a\\, b\\nATTENDEE:x" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))


def test_erased_candidates_leave_dead_links(http):  # noqa: F811
    application, _, _ = _booked(http)
    http.post(f"/applications/{application}/offer", json={"terms": "Terms"})
    links = [f"/public/default/{page}/{_link(http, application, page)}" for page in ("scorecard", "offer")]
    assert http.delete(f"/candidates/{_card(http, application)['candidate_id']}").status_code == 204
    assert [http.get(link).status_code for link in links] == [404, 404]


@pytest.mark.parametrize("change", [{"interviewer_email": "sam"}, {"meeting_link": "javascript:alert(1)"}])
def test_unsafe_contact_settings_are_refused(http, change):  # noqa: F811
    requisition, _ = _job(http, None)
    assert http.put(f"/requisitions/{requisition}/autopilot", json={**FULL, **change}).status_code == 422


def test_questions_start_with_what_is_missing():
    asked = hire.questions({"matches": [
        {"requirement": "Python", "score": 90, "missing": []}, {"requirement": "AWS", "score": 10, "missing": ["aws"]},
        {"requirement": "3+ years of experience", "score": 0, "missing": []}]})
    assert len(asked) == 2
    assert "aws" in asked[0] and "Python" in asked[1]


def test_worker_finds_new_organizations_without_configuration():
    base = RunStore("sqlite://", "default")
    base.create_schema()
    now = datetime.now(timezone.utc)
    with base._sessions.begin() as session:
        for tenant, status in (("new-customer", "active"), ("closed", "suspended")):
            session.add(Tenant(tenant_id=tenant, slug=tenant, display_name=tenant, status=status, created_at=now))
            session.flush()
            session.add(BackgroundJob(job_id=tenant, tenant_id=tenant, dedup_key="x", kind="mark_due_tasks",
                                      status="queued", available_at=now, attempts=0, payload={}, created_at=now))
    assert base.tenants_with_work() == ["new-customer"]
    assert process_one(base.for_tenant("new-customer"))
    assert base.tenants_with_work() == []
    base.engine.dispose()


def test_sole_administrator_can_approve_their_own_job(http):  # noqa: F811
    job = http.post("/requisitions", json={"title": "First hire"}).json()["requisition_id"]
    approval = http.post(f"/requisitions/{job}/submit").json()["approval_id"]
    decided = http.post(f"/requisitions/{job}/approvals/{approval}/decision", json={"decision": "approved"})
    assert decided.status_code == 200
    with http.store._sessions() as session:
        assert len(session.scalars(select(TenantMembership).where(TenantMembership.role == "admin")).all()) == 1


@pytest.mark.parametrize("accept, status", [(True, "hired"), (False, "withdrawn")])
def test_offer_closes_an_application_whose_workflow_has_no_closing_stage(http, accept, status):  # noqa: F811
    stages = [{"key": key, "label": key.title()} for key in ("new", "screen", "interview")]
    workflow = http.post("/workflows", json={"key": "short", "stages": stages}).json()["workflow_id"]
    application, _, _ = _booked(http)
    with http.store._sessions.begin() as session:
        session.scalar(select(Requisition)).workflow_id = workflow
    assert http.post(f"/applications/{application}/offer", json={"terms": "Terms"}).status_code == 204
    http.post("/public/default/offer/" + _link(http, application, "offer"), json={"accept": accept})
    assert _card(http, application)["status"] == status


@pytest.mark.parametrize("asked, score", [
    ("2+ years of experience", 1.0), ("At least 6 years of relevant experience", 1.0), ("12 years experience", 0.5)])
def test_length_of_experience_is_compared_by_dates_not_wording(asked, score):
    result = screen(f"Night Manager\nRequirements:\n- Customer service\n- {asked}",
                    {"c": "Duty Manager\nGrand Pier 2018 - 2024\nCustomer service lead"})
    match = next(m for m in result.scores[0].matches if m.requirement == asked)
    assert match.score == score and "6 years" in match.evidence
