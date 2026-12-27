"""What production depends on: refusing bad settings, reporting failures, and not leaking data while doing so."""

import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from recruitrag import alerts, health, preflight
from recruitrag.api import MAX_ORGANIZATIONS_PER_PERSON, create_app
from recruitrag.auth import Principal, current_principal
from recruitrag.settings import validate_public_url
from recruitrag.storage import BackgroundJob, RunStore
from recruitrag.worker import process_one


@pytest.fixture
def store(monkeypatch):
    for name in ("SMTP_HOST", "SMTP_FROM", "ALERT_EMAIL", "ALERT_WEBHOOK_URL", "BACKUP_MARKER_FILE"):
        monkeypatch.delenv(name, raising=False)
    alerts._sent.clear()
    result = RunStore("sqlite://", "default")
    result.create_schema()
    yield result
    result.engine.dispose()


def _job(store, **values):
    now = datetime.now(timezone.utc)
    with store._sessions.begin() as session:
        session.add(BackgroundJob(**{"job_id": "job", "tenant_id": "default", "dedup_key": "k", "kind": "unknown",
                                     "status": "queued", "available_at": now, "attempts": 0, "created_at": now, **values}))


@pytest.mark.parametrize("url, valid", [
    ("https://app.example.com", True), ("https://app.example.com/", True), ("", False), ("http://app.example.com", False),
    ("https://app.example.com/path", False), ("https://user:pass@app.example.com", False)])
def test_production_needs_a_public_https_address(monkeypatch, url, valid):
    monkeypatch.setenv("RECRUITRAG_ENV", "production")
    monkeypatch.setenv("RECRUITRAG_WEB_URL", url)
    if valid:
        validate_public_url()
    else:
        with pytest.raises(RuntimeError, match="RECRUITRAG_WEB_URL"):
            validate_public_url()


def test_the_worker_does_not_need_the_web_framework():
    code = "import sys; sys.modules['fastapi'] = None; import recruitrag.worker, recruitrag.retention"
    subprocess.run([sys.executable, "-c", code], check=True, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})


def test_status_names_late_work_and_missing_backups(store, monkeypatch, tmp_path):
    with TestClient(create_app(store)) as http:
        assert http.get("/status").json() == {"status": "ok", "problems": []}
        _job(store, available_at=datetime.now(timezone.utc) - timedelta(minutes=20))
        monkeypatch.setenv("BACKUP_MARKER_FILE", str(tmp_path / "last-success"))
        response = http.get("/status")
        assert response.status_code == 503 and response.json()["problems"] == ["worker", "backup"]
        (tmp_path / "last-success").touch()
        assert http.get("/status").json()["problems"] == ["worker"]
        old = time.time() - 27 * 3600
        os.utime(tmp_path / "last-success", (old, old))
        assert "backup" in health.problems(store)


def test_a_job_that_gives_up_raises_one_alert(store, monkeypatch):
    raised = []
    monkeypatch.setattr(alerts, "alert", lambda service, problem: raised.append((service, problem)))
    _job(store, attempts=3)
    assert process_one(store) and raised == []
    with store._sessions.begin() as session:
        session.get(BackgroundJob, "job").available_at = datetime.now(timezone.utc)
    assert process_one(store)
    assert len(raised) == 1 and raised[0][0] == "worker" and "ValueError at worker.py" in raised[0][1]


def test_unexpected_errors_are_reported_without_their_content(store, monkeypatch, caplog):
    raised = []
    monkeypatch.setattr(alerts, "alert", lambda service, problem: raised.append(problem))
    monkeypatch.setattr(RunStore, "list_requisitions", lambda *a, **k: (_ for _ in ()).throw(ValueError("ada@" + "example.com")))
    with caplog.at_level(logging.INFO, logger="recruitrag.api"), TestClient(create_app(store)) as http:
        response = http.get("/requisitions")
    assert response.status_code == 500 and response.headers["X-Request-ID"]
    assert len(raised) == 1 and raised[0].startswith("ValueError")
    assert "ada@example.com" not in response.text + raised[0] + caplog.text


def test_private_links_stay_out_of_the_request_log(store, caplog):
    with caplog.at_level(logging.INFO, logger="recruitrag.api"), TestClient(create_app(store)) as http:
        http.get("/public/default/offer/secret-token-of-a-candidate")
    assert "/public/{tenant_id}/offer/{token}" in caplog.text and "secret-token" not in caplog.text


def test_alerts_reach_the_webhook_once_an_hour_and_retry_after_failure(monkeypatch):
    calls, fail = [], [True]

    class Opened:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def urlopen(request, timeout):
        calls.append(json.loads(request.data)["text"])
        if fail[0]:
            raise OSError("down")
        return Opened()

    class Now:
        def __init__(self, target, **_):
            self.start = target

    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example.com/x")
    monkeypatch.delenv("ALERT_EMAIL", raising=False)
    monkeypatch.setattr(alerts.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(alerts.threading, "Thread", Now)
    alerts._sent.clear()
    alerts.alert("api", "broken")
    fail[0] = False
    alerts.alert("api", "broken")
    alerts.alert("api", "broken")
    assert calls == ["RecruitRAG api: broken"] * 2


def test_one_person_cannot_create_unlimited_organizations(store):
    app = create_app(store)
    app.dependency_overrides[current_principal] = lambda: Principal(
        "stranger", frozenset(), "stranger@example.com", email_verified=True, issuer="https://id.example.com")
    with TestClient(app) as http:
        codes = [http.post("/organizations", json={"slug": f"company-{n}", "display_name": f"Company {n}"}).status_code
                 for n in range(MAX_ORGANIZATIONS_PER_PERSON + 1)]
    assert codes == [201] * MAX_ORGANIZATIONS_PER_PERSON + [409]


def test_preflight_explains_what_is_missing(monkeypatch):
    for name in ("SMTP_HOST", "SMTP_FROM", "STRIPE_SECRET_KEY", "BACKUP_REMOTE", "ALERT_EMAIL", "ALERT_WEBHOOK_URL",
                 "RECRUITRAG_WEB_URL", "OIDC_JWKS_URL", "OIDC_ALLOWED_EMAIL_DOMAINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RECRUITRAG_ENV", "production")
    results = {name: level for level, name, _ in preflight.check_settings()}
    assert results == {"Sign-in and encryption settings": "FAIL", "Public address": "FAIL", "Who can sign up": "WARN",
                       "Billing": "WARN", "Alerts": "WARN", "Off-site backups": "WARN"}
    assert preflight.check_email(None)[0] == "FAIL" and preflight.check_sign_in()[0] == "FAIL"
    monkeypatch.setenv("STRIPE_SECRET_KEY", "x")
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    assert ("FAIL", "Billing") in {(level, name) for level, name, _ in preflight.check_settings()}


@pytest.mark.parametrize("configured, claimed, extra, accepted", [
    ("https://api.workos.com", "https://api.workos.com/", {}, True),
    ("https://api.workos.com/", "https://api.workos.com", {}, True),
    ("https://api.workos.com/", "https://api.workos.com.evil.example/", {}, False),
    ("https://api.workos.com/", "https://api.workos.com/", {"sub_type": "agent"}, False),
    ("https://api.workos.com/", "https://api.workos.com/", {"sub_profile": "widget"}, False)])
def test_only_people_from_the_configured_issuer_are_accepted(monkeypatch, configured, claimed, extra, accepted):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    token = jwt.encode({"sub": "u", "iss": claimed, "iat": now, "exp": now + 60, "client_id": "c", **extra}, key, algorithm="RS256")
    for name, value in {"RECRUITRAG_ENV": "production", "RECRUITRAG_AUTH_MODE": "oidc", "OIDC_ISSUER_URL": configured,
                        "OIDC_JWKS_URL": "https://api.workos.com/keys", "OIDC_CLIENT_ID": "c"}.items():
        monkeypatch.setenv(name, value)
    for name in ("OIDC_AUDIENCE", "OIDC_ALLOWED_EMAIL_DOMAINS", "OIDC_REQUIRED_GROUPS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("recruitrag.auth._jwks_client", lambda _: SimpleNamespace(
        get_signing_key_from_jwt=lambda __: SimpleNamespace(key=key.public_key())))
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    if accepted:
        assert current_principal(credentials).issuer == configured
    else:
        with pytest.raises(HTTPException):
            current_principal(credentials)
