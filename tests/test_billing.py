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
