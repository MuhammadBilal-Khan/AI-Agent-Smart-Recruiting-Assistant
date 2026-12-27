"""From a submitted resume to a booked interview, with a person deciding every rejection."""

import re
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from recruitrag import autopilot
from recruitrag.api import create_app
from recruitrag.privacy import protect_payload, unprotect_payload
from recruitrag.storage import (
    ApplicationAssessment, BookingLink, CandidateCommunication, Interview, Requisition, RunStore,
)
from recruitrag.worker import process_one
from test_careers_portal import _create_requisition

DESCRIPTION = "Build our platform.\n\nRequirements:\n- Strong Python skills\n- SQL and Docker\n- 3+ years of experience"
STRONG = b"Ada Example\nPython developer 2018 - 2024\nBuilt Python services with SQL and Docker for 6 years"
WEAK = b"Bo Example\nPastry chef 2018 - 2024\nBaked bread"
SETTINGS = {"enabled": True, "advance_score": 60, "decline_score": 40, "interviewer": "Sam", "timezone": "Europe/London",
            "weekdays": [0, 1, 2, 3, 4, 5, 6], "start_hour": 9, "end_hour": 11, "duration_minutes": 60}


@pytest.fixture
def http(monkeypatch):
    for name in ("SMTP_HOST", "SMTP_FROM"):
        monkeypatch.delenv(name, raising=False)
    store = RunStore("sqlite://", "default")
    store.create_schema()
    with TestClient(create_app(store)) as client:
        client.store = store
        yield client
    store.engine.dispose()


def _job(http, settings=SETTINGS):
    requisition = _create_requisition(http.store, "Engineer", "approved")["requisition_id"]
    with http.store._sessions.begin() as session:
        session.get(Requisition, requisition).description = DESCRIPTION
    slug = http.store.publish_requisition(requisition, "local-development")["public_slug"]
    if settings:
        assert http.put(f"/requisitions/{requisition}/autopilot", json=settings).status_code == 200
    return requisition, slug


def _apply(http, slug, resume, email="ada@example.com", name="Ada Example"):
    response = http.post(f"/public/default/jobs/{slug}/applications",
                         data={"name": name, "email": email, "consent": "true"}, files={"resume": ("cv.txt", resume)})
    assert response.status_code == 201, response.text
    while process_one(http.store):
        pass
    assert {job["status"] for job in http.store.list_jobs()} <= {"completed", "queued"}
    return response.json()["application_id"]


def _card(http, application_id):
    return next(card for card in http.get("/pipeline").json()["cards"] if card["application_id"] == application_id)


def _link(http, application_id, page):
    """The private link of this kind that was written into one of the messages."""
    with http.store._sessions() as session:
        bodies = [unprotect_payload(body)["body"] for body in session.scalars(
            select(CandidateCommunication.body_encrypted).where(CandidateCommunication.application_id == application_id))]
    return next(m.group(1) for body in bodies if (m := re.search(rf"/{page}/default/(\S+)", body)))


def _booking_path(http, application_id):
    return "/public/default/booking/" + _link(http, application_id, "book")


def test_strong_candidate_goes_from_resume_to_booked_interview_untouched(http):
    _, slug = _job(http)
    application = _apply(http, slug, STRONG)
    card = _card(http, application)
    assert (card["stage"], card["outcome"], card["recommendation"]) == ("screen", "advanced", "advance")
    assert "Ada" not in str(card)  # the board stays blind
    evidence = [match["evidence"] for match in http.get(f"/applications/{application}/assessment").json()["matches"]]
    assert any(evidence) and not any(text.startswith("[") for text in evidence)

    path = _booking_path(http, application)
    offered = http.get(path).json()
    assert offered["role"] == "Engineer" and offered["slots"]
    assert http.post(path, json={"starts_at": offered["slots"][0]}).status_code == 201
    card = _card(http, application)
    assert card["stage"] == "interview" and card["interview_at"] == offered["slots"][0]
    assert http.get(path).json()["booked_at"] == offered["slots"][0]
    week = http.get("/autopilot/activity").json()["week"]
    assert week == {"applications": 1, "assessed": 1, "advanced": 1, "interviews": 1, "hired": 0}


def test_weak_candidate_is_never_rejected_without_a_person(http):
    _, slug = _job(http)
    application = _apply(http, slug, WEAK, "bo@example.com", "Bo Example")
    card = _card(http, application)
    assert (card["status"], card["stage"], card["outcome"], card["recommendation"]) == (
        "active", "new", "waiting", "decline")
    assert len(http.get(f"/applications/{application}/communications").json()) == 1  # only "we received it"
    assert http.post(f"/applications/{application}/decision", json={"decision": "decline"}).status_code == 204
    assert _card(http, application)["status"] == "rejected"
    assert len(http.get(f"/applications/{application}/communications").json()) == 2
    assert http.post(f"/applications/{application}/decision", json={"decision": "decline"}).status_code == 409


def test_autopilot_off_scores_but_waits_and_a_person_can_advance(http):
    _, slug = _job(http, {**SETTINGS, "enabled": False})
    application = _apply(http, slug, STRONG)
    assert _card(http, application)["outcome"] == "waiting" and _card(http, application)["stage"] == "new"
    assert http.post(f"/applications/{application}/decision", json={"decision": "advance"}).status_code == 204
    assert _card(http, application)["stage"] == "screen"
    assert http.get(_booking_path(http, application)).status_code == 200


def test_a_retried_job_does_not_advance_or_invite_twice(http):
    _, slug = _job(http)
    application = _apply(http, slug, STRONG)
    assert autopilot.assess(http.store, application) == "advance"
    assert _card(http, application)["stage"] == "screen"
    assert len(http.get(f"/applications/{application}/communications").json()) == 2  # received, invited


def test_one_interviewer_cannot_be_booked_twice_across_roles(http):
    paths = []
    for number in range(2):
        _, slug = _job(http)
        paths.append(_booking_path(http, _apply(http, slug, STRONG, f"ada{number}@example.com")))
    slot = http.get(paths[0]).json()["slots"][0]
    assert http.post(paths[0], json={"starts_at": slot}).status_code == 201
    assert slot not in http.get(paths[1]).json()["slots"]
    assert http.post(paths[1], json={"starts_at": slot}).status_code == 409


def test_invalid_or_expired_booking_links_are_refused(http):
    _, slug = _job(http)
    path = _booking_path(http, _apply(http, slug, STRONG))
    assert http.get(path[:-1] + "x").status_code == 404
    slot = http.get(path).json()["slots"][0]
    assert http.post(path, json={"starts_at": "2020-01-01T09:00:00Z"}).status_code == 409
    with http.store._sessions.begin() as session:
        session.scalar(select(BookingLink)).expires_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert http.post(path, json={"starts_at": slot}).status_code == 404


def test_unscorable_job_goes_to_a_person(http):
    requisition, slug = _job(http)
    with http.store._sessions.begin() as session:
        session.get(Requisition, requisition).description = "Come and work with us."
    card = _card(http, _apply(http, slug, STRONG))
    assert card["score"] is None and card["recommendation"] == "review" and card["stage"] == "new"


def test_erasure_and_export_cover_assessments_and_booking_links(http):
    _, slug = _job(http)
    candidate = _card(http, _apply(http, slug, STRONG))["candidate_id"]
    assert http.get(f"/candidates/{candidate}/export").json()["assessments"][0]["details"]["skills"]
    assert http.delete(f"/candidates/{candidate}").status_code == 204
    with http.store._sessions() as session:
        for model in (ApplicationAssessment, BookingLink, CandidateCommunication, Interview):
            assert session.scalars(select(model)).all() == []
    assert http.get("/pipeline").json()["cards"] == []


def test_slots_respect_hours_weekdays_time_zone_and_clock_changes():
    settings = {**SETTINGS, "weekdays": [0], "timezone": "Europe/London"}
    now = datetime(2026, 3, 20, 12, tzinfo=timezone.utc)  # clocks go forward on 29 March
    slots = autopilot.open_slots(settings, [], now)
    assert [slot.isoformat() for slot in slots] == [
        "2026-03-23T09:00:00+00:00", "2026-03-23T10:00:00+00:00",
        "2026-03-30T08:00:00+00:00", "2026-03-30T09:00:00+00:00"]
    busy = [(slots[0] + timedelta(minutes=30), slots[0] + timedelta(minutes=40))]
    assert slots[0] not in autopilot.open_slots(settings, busy, now)


@pytest.mark.parametrize("change", [
    {"decline_score": 80}, {"timezone": "Mars/Base"}, {"interviewer": " "}, {"start_hour": 10, "end_hour": 10},
])
def test_unsafe_settings_are_refused(http, change):
    requisition, _ = _job(http, None)
    assert http.put(f"/requisitions/{requisition}/autopilot", json={**SETTINGS, **change}).status_code == 422
    assert http.get(f"/requisitions/{requisition}/autopilot").json()["enabled"] is False


def test_messages_are_emailed_once_when_smtp_is_configured(http, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "jobs@example.com")
    smtp = MagicMock()
    monkeypatch.setattr("smtplib.SMTP", smtp)
    _, slug = _job(http)
    application = _apply(http, slug, STRONG)
    sent = smtp.return_value.__enter__.return_value.send_message
    assert sent.call_count == 2 and sent.call_args.args[0]["To"] == "ada@example.com"
    message = http.get(f"/applications/{application}/communications").json()[0]
    assert message["status"] == "sent"
    autopilot.send_email(http.store, message["communication_id"])
    assert sent.call_count == 2
    assert http.post(f"/communications/{message['communication_id']}/send").status_code == 409


def test_drafts_wait_when_email_is_not_connected(http):
    _, slug = _job(http)
    application = _apply(http, slug, STRONG)
    message = http.get(f"/applications/{application}/communications").json()[0]
    assert message["status"] == "draft"
    assert http.post(f"/communications/{message['communication_id']}/send").status_code == 409
