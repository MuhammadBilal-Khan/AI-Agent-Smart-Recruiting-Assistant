from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from recruitrag.api import create_app
from recruitrag.rate_limit import client_address, limits_from_environment
from recruitrag.storage import RateLimitCounter, RunStore
from test_careers_portal import _application_form, _create_requisition, _resume


@pytest.fixture
def store():
    store = RunStore("sqlite://", "careers-test")
    store.create_schema()
    yield store
    store.engine.dispose()


def _apply_path(store):
    requisition = _create_requisition(store, "Engineer", "approved")
    slug = store.publish_requisition(requisition["requisition_id"], "local-development")["public_slug"]
    return f"/public/careers-test/jobs/{slug}/applications"


def _apply(client, path, number, address):
    return client.post(path, data=_application_form(f"a{number}@example.com"), files={"resume": _resume()},
                       headers={"X-Forwarded-For": address})


def test_each_client_is_limited_without_storing_its_address(monkeypatch, store):
    monkeypatch.setenv("PUBLIC_APPLICATIONS_PER_CLIENT_HOUR", "2")
    path = _apply_path(store)
    with TestClient(create_app(store), client=("127.0.0.1", 5000)) as client:
        # A forged leading entry does not give the same client a fresh allowance.
        statuses = [_apply(client, path, n, f"198.51.100.{n}, 203.0.113.7").status_code for n in range(3)]
        assert statuses == [201, 201, 429]
        blocked = _apply(client, path, 4, "203.0.113.7")
        assert 1 <= int(blocked.headers["Retry-After"]) <= 3600
        assert "Try again in" in blocked.json()["detail"]
        assert _apply(client, path, 5, "203.0.113.8").status_code == 201
        assert client.get("/candidates").json()
        assert len(client.get("/candidates").json()) == 3
    with store._sessions() as session:
        assert all("203.0.113" not in row.bucket for row in session.scalars(select(RateLimitCounter)))


def test_organization_limit_holds_across_addresses(monkeypatch, store):
    monkeypatch.setenv("PUBLIC_APPLICATIONS_PER_ORGANIZATION_HOUR", "2")
    path = _apply_path(store)
    with TestClient(create_app(store), client=("127.0.0.1", 5000)) as client:
        assert [_apply(client, path, n, f"203.0.113.{n}").status_code for n in range(3)] == [201, 201, 429]


def test_zero_disables_limits(monkeypatch, store):
    monkeypatch.setenv("PUBLIC_APPLICATIONS_PER_CLIENT_HOUR", "0")
    monkeypatch.setenv("PUBLIC_APPLICATIONS_PER_ORGANIZATION_HOUR", "0")
    path = _apply_path(store)
    with TestClient(create_app(store), client=("127.0.0.1", 5000)) as client:
        assert _apply(client, path, 1, "203.0.113.1").status_code == 201
    with store._sessions() as session:
        assert session.scalars(select(RateLimitCounter)).all() == []


def test_window_resets_and_old_counters_are_removed(store):
    now = datetime(2026, 1, 1, 10, 59, 30, tzinfo=timezone.utc)
    assert store.consume_rate_limits([("x", 1)], 3600, now) is None
    assert store.consume_rate_limits([("x", 1)], 3600, now) == 30
    assert store.consume_rate_limits([("x", 1)], 3600, now + timedelta(seconds=30)) is None
    with store._sessions() as session:
        assert len(session.scalars(select(RateLimitCounter)).all()) == 1


@pytest.mark.parametrize("peer, forwarded, expected", [
    ("203.0.113.9", "198.51.100.1", "203.0.113.9"),  # untrusted peers cannot choose an address
    ("127.0.0.1", "198.51.100.1, 203.0.113.9", "203.0.113.9"),
    ("::ffff:127.0.0.1", "203.0.113.9:4431", "203.0.113.9"),
    ("127.0.0.1", "2001:db8::1", "2001:db8::/64"),
    ("127.0.0.1", "", None),  # a proxy that hides the client is not limited itself
    ("127.0.0.1", "203.0.113.9, unknown", None),
    ("127.0.0.1", "127.0.0.2", None),  # every hop is a proxy, so nobody shares its limit
])
def test_client_address(monkeypatch, peer, forwarded, expected):
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)
    assert client_address(peer, forwarded, limits_from_environment().trusted_proxies) == expected


@pytest.mark.parametrize("name, value", [
    ("PUBLIC_APPLICATIONS_PER_CLIENT_HOUR", "-1"), ("TRUSTED_PROXY_CIDRS", "everyone"),
])
def test_invalid_settings_stop_startup(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        limits_from_environment()
