import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from recruitrag.api import create_app
from recruitrag.storage import RunStore


def _signed_event(body: dict, secret: str) -> tuple[bytes, str]:
    payload = json.dumps(body, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signed = timestamp.encode() + b"." + payload
    signature = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return payload, f"t={timestamp},v1={signature}"


def test_stripe_checkout_uses_configured_price_and_idempotency(monkeypatch):
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_configured")
    monkeypatch.setenv("STRIPE_PRICE_STARTER", "price_starter123")
    monkeypatch.setenv("RECRUITRAG_WEB_URL", "http://localhost:3000")
    create_session = Mock(return_value=SimpleNamespace(id="cs_test_123", url="https://checkout.stripe.test/session"))
    client = SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(
        sessions=SimpleNamespace(create=create_session),
    )))
    monkeypatch.setattr("recruitrag.api._stripe_client", lambda: client)

    store = RunStore("sqlite://", "default")
    store.create_schema()
    try:
        with TestClient(create_app(store)) as http:
            plans = http.get("/billing/plans")
            assert plans.status_code == 200
            assert plans.json() == [{"plan_id": "starter", "name": "Starter", "price_id": "price_starter123"}]
            response = http.post("/billing/checkout", json={
                "price_id": "price_starter123",
                "idempotency_key": "checkout-request-123456",
            })
            assert response.status_code == 200, response.text
            assert response.json()["checkout_url"].startswith("https://checkout.stripe.test/")
            params = create_session.call_args.args[0]
            assert params["subscription_data"]["metadata"]["tenant_id"] == "default"
            assert params["success_url"] == "http://localhost:3000/?billing=success"
            assert create_session.call_args.kwargs["options"]["idempotency_key"] == "checkout-request-123456"
    finally:
        store.engine.dispose()


def test_stripe_webhook_signature_and_invoice_event_are_idempotent(monkeypatch):
    secret = "whsec_local_test"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    now = int(time.time())
    event = {
        "id": "evt_invoice_123",
        "type": "invoice.paid",
        "data": {"object": {
            "id": "in_123",
            "metadata": {"tenant_id": "default"},
            "status": "paid",
            "amount_due": 12500,
            "amount_paid": 12500,
            "currency": "usd",
            "created": now,
            "status_transitions": {"paid_at": now},
            "hosted_invoice_url": "https://invoice.stripe.test/in_123",
            "invoice_pdf": None,
        }},
    }
    payload, signature = _signed_event(event, secret)
    store = RunStore("sqlite://", "default")
    store.create_schema()
    try:
        with TestClient(create_app(store)) as http:
            invalid = http.post("/billing/stripe/webhook", content=payload, headers={"Stripe-Signature": "invalid"})
            assert invalid.status_code == 400
            first = http.post("/billing/stripe/webhook", content=payload, headers={"Stripe-Signature": signature})
            assert first.status_code == 200 and first.json()["processed"] is True
            replay = http.post("/billing/stripe/webhook", content=payload, headers={"Stripe-Signature": signature})
            assert replay.status_code == 200 and replay.json()["processed"] is False
            billing = http.get("/billing").json()
            assert billing["invoices"][0]["invoice_id"] == "in_123"
            assert billing["invoices"][0]["amount_paid"] == 12500
    finally:
        store.engine.dispose()


def test_subscription_status_survives_out_of_order_checkout_event():
    store = RunStore("sqlite://", "default")
    store.create_schema()
    try:
        store.apply_stripe_event("evt_1", "customer.subscription.created", {
            "id": "sub_1", "customer": "cus_1", "status": "active",
            "items": {"data": [{"price": {"id": "price_1"}, "current_period_start": 1_700_000_000,
                                "current_period_end": 1_702_592_000}]},
        }, "default")
        store.apply_stripe_event("evt_2", "checkout.session.completed", {
            "customer": "cus_1", "subscription": "sub_1", "metadata": {"price_id": "price_1"},
        }, "default")
        subscription = store.billing_summary()["subscription"]
        assert subscription["status"] == "active"
        assert subscription["current_period_end"].startswith("2023-12-14")
        store.apply_stripe_event("evt_3", "checkout.session.completed", {
            "customer": "cus_1", "subscription": "sub_2", "metadata": {},
        }, "default")
        assert store.billing_summary()["subscription"]["status"] == "pending"
    finally:
        store.engine.dispose()


def test_late_stripe_events_do_not_undo_newer_ones():
    store = RunStore("sqlite://", "default")
    store.create_schema()
    numbers = iter(range(100))

    def subscription(kind, name, status, created):
        store.apply_stripe_event(f"evt_{next(numbers)}", f"customer.subscription.{kind}",
                                 {"id": name, "customer": "cus_1", "status": status}, "default", created)
        return store.billing_summary()["subscription"]["status"]

    def invoice(kind, status, created):
        store.apply_stripe_event(f"evt_{next(numbers)}", f"invoice.{kind}", {"id": "in_1", "status": status},
                                 "default", created)
        return store.billing_summary()["invoices"][0]["status"]

    try:
        assert subscription("updated", "sub_1", "active", 100) == "active"
        assert subscription("created", "sub_1", "incomplete", 100) == "active"
        assert subscription("created", "sub_2", "active", 200) == "active"
        assert subscription("deleted", "sub_1", "canceled", 300) == "active"
        assert subscription("deleted", "sub_2", "canceled", 400) == "canceled"
        assert subscription("updated", "sub_2", "active", 350) == "canceled"
        assert subscription("created", "sub_3", "active", 500) == "active"
        assert invoice("paid", "paid", 100) == "paid"
        assert invoice("finalized", "open", 100) == "paid"
    finally:
        store.engine.dispose()


def test_checkout_adopts_a_subscription_whose_events_are_slightly_older():
    store = RunStore("sqlite://", "default")
    store.create_schema()
    try:
        store.apply_stripe_event("evt_1", "checkout.session.completed",
                                 {"customer": "cus_1", "subscription": "sub_1", "metadata": {}}, "default", 101)
        store.apply_stripe_event("evt_2", "customer.subscription.created",
                                 {"id": "sub_1", "customer": "cus_1", "status": "active"}, "default", 100)
        assert store.billing_summary()["subscription"]["status"] == "active"
    finally:
        store.engine.dispose()
