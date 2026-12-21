from datetime import datetime, timedelta, timezone
import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from recruitrag.api import create_app
from recruitrag.auth import Principal, current_principal
from recruitrag.storage import (
    TenantInvitation,
    TenantInvitationError,
    TenantMembershipConflict,
    RunStore,
)


def test_organization_membership_and_single_use_invitation():
    store = RunStore("sqlite:///:memory:", organization_id="default")
    store.create_schema()
    try:
        organizations = store.organizations_for_identity(issuer="local", subject="local-development")
        assert [organization["tenant_id"] for organization in organizations] == ["default"]
        admin = store.list_organization_members()[0]
        assert admin["role"] == "admin"

        invitation = store.create_tenant_invitation(
            "Recruiter@Example.com", "recruiter", admin["user_id"], "local-development"
        )
        with store._sessions() as session:
            stored_hash = session.scalar(
                select(TenantInvitation.token_hash).where(
                    TenantInvitation.invitation_id == invitation["invitation_id"]
                )
            )
        assert stored_hash == hashlib.sha256(invitation["token"].encode("ascii")).hexdigest()
        assert stored_hash != invitation["token"]
        assert store.list_tenant_invitations()[0]["email"] == "recruiter@example.com"
        with pytest.raises(TenantInvitationError, match="pending invitation"):
            store.create_tenant_invitation(
                "recruiter@example.com", "viewer", admin["user_id"], "local-development"
            )
        with pytest.raises(TenantInvitationError):
            store.accept_tenant_invitation(
                invitation["token"],
                issuer="workos",
                subject="invitee-1",
                email="another@example.com",
            )

        accepted = store.accept_tenant_invitation(
            invitation["token"],
            issuer="workos",
            subject="invitee-1",
            email="RECRUITER@example.com",
        )
        assert accepted["tenant_id"] == "default"
        assert accepted["role"] == "recruiter"
        assert store.membership_role(issuer="workos", subject="invitee-1", tenant_id="default") == "recruiter"
        with pytest.raises(TenantInvitationError):
            store.accept_tenant_invitation(
                invitation["token"],
                issuer="workos",
                subject="invitee-1",
                email="recruiter@example.com",
            )
    finally:
        store.engine.dispose()


def test_expired_invitation_is_not_listed_or_accepted():
    store = RunStore("sqlite:///:memory:", organization_id="default")
    store.create_schema()
    try:
        admin = store.list_organization_members()[0]
        invitation = store.create_tenant_invitation(
            "recruiter@example.com", "viewer", admin["user_id"], "local-development"
        )
        with store._sessions.begin() as session:
            session.execute(
                update(TenantInvitation)
                .where(TenantInvitation.invitation_id == invitation["invitation_id"])
                .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
        with pytest.raises(TenantInvitationError, match="invalid or expired"):
            store.accept_tenant_invitation(
                invitation["token"],
                issuer="workos",
                subject="invitee-2",
                email="recruiter@example.com",
            )
        assert store.list_tenant_invitations() == []
        renewed = store.create_tenant_invitation(
            "recruiter@example.com", "viewer", admin["user_id"], "local-development"
        )
        assert renewed["status"] == "pending"
    finally:
        store.engine.dispose()


def test_last_active_administrator_cannot_be_demoted():
    store = RunStore("sqlite:///:memory:", organization_id="default")
    store.create_schema()
    try:
        admin = store.list_organization_members()[0]
        with pytest.raises(TenantMembershipConflict, match="last active administrator"):
            store.update_organization_membership(
                admin["membership_id"], role="viewer", status=None, actor_sub="local-development"
            )

        store.grant_membership(
            issuer="workos",
            subject="second-admin",
            email="second@example.com",
            tenant_id="default",
            role="admin",
        )
        second = next(member for member in store.list_organization_members() if member["email"] == "second@example.com")
        updated = store.update_organization_membership(
            admin["membership_id"], role="recruiter", status="active", actor_sub="local-development"
        )
        assert updated["role"] == "recruiter"
        assert second["role"] == "admin"
    finally:
        store.engine.dispose()


def test_invitation_api_requires_verified_email_and_lists_orgs():
    store = RunStore("sqlite:///:memory:", organization_id="default")
    app = create_app(store)
    try:
        with TestClient(app) as client:
            organizations = client.get("/organizations")
            assert organizations.status_code == 200
            assert organizations.json()[0]["tenant_id"] == "default"
            members = client.get("/organization/members")
            assert members.status_code == 200
            assert members.json()[0]["role"] == "admin"
            assert client.patch(
                f"/organization/members/{members.json()[0]['membership_id']}",
                json={"role": "viewer"},
            ).status_code == 409

            invitation = client.post(
                "/organization/invitations",
                json={"email": "new@example.com", "role": "viewer"},
            )
            assert invitation.status_code == 201, invitation.text
            token = invitation.json()["token"]
            assert client.post(
                "/organizations/invitations/accept", json={"token": "é" * 40}
            ).status_code == 422

            principal = Principal(
                subject="new-user",
                roles=frozenset(),
                email="new@example.com",
                issuer="workos",
                email_verified=False,
            )
            app.dependency_overrides[current_principal] = lambda: principal
            assert client.post("/organizations/invitations/accept", json={"token": token}).status_code == 403

            principal = Principal(
                subject="new-user",
                roles=frozenset(),
                email="new@example.com",
                issuer="workos",
                email_verified=True,
            )
            accepted = client.post("/organizations/invitations/accept", json={"token": token})
            assert accepted.status_code == 200, accepted.text
            assert accepted.json()["role"] == "viewer"
            assert any(org["tenant_id"] == "default" for org in client.get("/organizations").json())
    finally:
        store.engine.dispose()


def test_verified_identity_can_create_an_organization():
    store = RunStore("sqlite:///:memory:", organization_id="default")
    app = create_app(store)
    try:
        with TestClient(app) as client:
            principal = Principal(
                subject="founder-1",
                roles=frozenset(),
                email="founder@example.com",
                issuer="workos",
                email_verified=True,
            )
            app.dependency_overrides[current_principal] = lambda: principal
            created = client.post(
                "/organizations",
                json={"slug": "example-team", "display_name": "Example Team"},
            )
            assert created.status_code == 201, created.text
            organization = created.json()
            assert organization["role"] == "admin"
            assert store.membership_role(
                issuer="workos", subject="founder-1", tenant_id=organization["tenant_id"]
            ) == "admin"
            assert client.get("/organizations").json()[0]["tenant_id"] == organization["tenant_id"]

            conflict = client.post(
                "/organizations",
                json={"slug": "example-team", "display_name": "Another Team"},
            )
            assert conflict.status_code == 409

            app.dependency_overrides[current_principal] = lambda: Principal(
                subject="unverified-founder",
                roles=frozenset(),
                email="unverified@example.com",
                issuer="workos",
                email_verified=False,
            )
            denied = client.post(
                "/organizations",
                json={"slug": "unverified-team", "display_name": "Unverified Team"},
            )
            assert denied.status_code == 403
    finally:
        store.engine.dispose()
