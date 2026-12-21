import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from recruitrag.auth import Principal, current_principal, require_admin, require_recruiter, validate_auth_configuration


def test_non_development_auth_configuration_fails_closed(monkeypatch):
    monkeypatch.setenv("RECRUITRAG_ENV", "production")
    monkeypatch.setenv("RECRUITRAG_AUTH_MODE", "disabled")
    with pytest.raises(RuntimeError, match="OIDC"):
        validate_auth_configuration()

    monkeypatch.setenv("RECRUITRAG_AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER_URL", "https://id.example.com")
    monkeypatch.setenv("OIDC_AUDIENCE", "recruitrag")
    monkeypatch.setenv("OIDC_JWKS_URL", "https://id.example.com/keys")
    monkeypatch.setenv("OIDC_ALLOWED_EMAIL_DOMAINS", "example.com")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    validate_auth_configuration()


def test_oidc_access_token_is_verified_and_scoped(monkeypatch):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    now = int(time.time())
    issuer = "https://id.example.com/"
    monkeypatch.setenv("RECRUITRAG_ENV", "production")
    monkeypatch.setenv("RECRUITRAG_AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER_URL", issuer)
    monkeypatch.setenv("OIDC_AUDIENCE", "recruitrag")
    monkeypatch.setenv("OIDC_JWKS_URL", "https://id.example.com/keys")
    monkeypatch.setenv("OIDC_ALLOWED_EMAIL_DOMAINS", "example.com")
    monkeypatch.setenv("OIDC_REQUIRED_GROUPS", "talent")
    monkeypatch.setenv("OIDC_ROLE_CLAIM", "roles")
    monkeypatch.setenv("OIDC_GROUP_CLAIM", "groups")

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, token):
            return SimpleNamespace(key=public_key)

    monkeypatch.setattr("recruitrag.auth._jwks_client", lambda url: FakeJwksClient())
    claims = {
        "iss": issuer,
        "aud": "recruitrag",
        "sub": "recruiter-42",
        "iat": now,
        "exp": now + 60,
        "email": "recruiter@example.com",
        "email_verified": True,
        "roles": ["recruiter"],
        "groups": ["talent"],
    }
    token = jwt.encode(claims, private_key, algorithm="RS256")
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    principal = current_principal(credentials)
    assert principal == Principal("recruiter-42", frozenset({"recruiter"}), "recruiter@example.com")
    require_recruiter(principal)
    with pytest.raises(HTTPException) as error:
        require_admin(principal)
    assert error.value.status_code == 403

    bad_token = jwt.encode({**claims, "aud": "other-app"}, private_key, algorithm="RS256")
    with pytest.raises(HTTPException) as error:
        current_principal(HTTPAuthorizationCredentials(scheme="Bearer", credentials=bad_token))
    assert error.value.status_code == 401


def test_oidc_client_id_validation_supports_workos_tokens_without_audience(monkeypatch):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    issuer = "https://api.workos.com/user_management/client_example"
    now = int(time.time())
    monkeypatch.setenv("RECRUITRAG_ENV", "production")
    monkeypatch.setenv("RECRUITRAG_AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER_URL", issuer)
    monkeypatch.setenv("OIDC_JWKS_URL", "https://api.workos.com/keys")
    monkeypatch.setenv("OIDC_CLIENT_ID", "client_example")
    monkeypatch.delenv("OIDC_AUDIENCE", raising=False)

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, token):
            return SimpleNamespace(key=private_key.public_key())

    monkeypatch.setattr("recruitrag.auth._jwks_client", lambda url: FakeJwksClient())
    claims = {
        "iss": issuer,
        "sub": "workos-user-1",
        "client_id": "client_example",
        "iat": now,
        "exp": now + 60,
        "email": "recruiter@example.com",
        "email_verified": True,
    }
    token = jwt.encode(claims, private_key, algorithm="RS256")
    principal = current_principal(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
    assert principal.issuer == issuer
    assert principal.email_verified

    wrong_client = jwt.encode({**claims, "client_id": "client_other"}, private_key, algorithm="RS256")
    with pytest.raises(HTTPException) as error:
        current_principal(HTTPAuthorizationCredentials(scheme="Bearer", credentials=wrong_client))
    assert error.value.status_code == 401
