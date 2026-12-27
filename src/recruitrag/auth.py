"""OIDC access-token validation and recruiter role checks."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientError, PyJWTError


_BEARER = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    subject: str
    roles: frozenset[str]
    email: str | None = None
    email_verified: bool = field(default=False, compare=False)
    issuer: str | None = field(default=None, compare=False)
    tenant_id: str | None = field(default=None, compare=False)
    user_id: str | None = field(default=None, compare=False)


def _csv_setting(name: str) -> set[str]:
    return {value.strip().lower() for value in os.getenv(name, "").split(",") if value.strip()}


def validate_auth_configuration() -> None:
    environment = os.getenv("RECRUITRAG_ENV", "development").lower()
    mode = os.getenv("RECRUITRAG_AUTH_MODE", "disabled").lower()
    if environment not in {"development", "test"} and mode != "oidc":
        raise RuntimeError("OIDC authentication (RECRUITRAG_AUTH_MODE=oidc) is required outside development.")
    if mode == "oidc":
        required = ("OIDC_ISSUER_URL", "OIDC_JWKS_URL")
        missing = [name for name in required if not os.getenv(name)]
        if not os.getenv("OIDC_AUDIENCE") and not os.getenv("OIDC_CLIENT_ID"):
            missing.append("OIDC_AUDIENCE or OIDC_CLIENT_ID")
        if missing:
            raise RuntimeError(f"Missing OIDC configuration: {', '.join(missing)}")
    if environment not in {"development", "test"}:
        encryption_key = os.getenv("DATA_ENCRYPTION_KEY")
        if not encryption_key:
            raise RuntimeError("DATA_ENCRYPTION_KEY is required outside development.")
        from cryptography.fernet import Fernet

        try:
            Fernet(encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as error:
            raise RuntimeError("DATA_ENCRYPTION_KEY must be a valid Fernet key.") from error


def validate_public_url() -> None:
    """Candidates receive links to this address, so production refuses to start without a real one."""
    if os.getenv("RECRUITRAG_ENV", "development").lower() in {"development", "test"}:
        return
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?/?", os.getenv("RECRUITRAG_WEB_URL", "").strip()):
        raise RuntimeError("RECRUITRAG_WEB_URL must be the public https:// address of the workspace outside development.")


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> PyJWKClient:
    return PyJWKClient(url, cache_keys=True, timeout=5)


def current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER),
) -> Principal:
    environment = os.getenv("RECRUITRAG_ENV", "development").lower()
    mode = os.getenv("RECRUITRAG_AUTH_MODE", "disabled").lower()
    if mode == "disabled" and environment in {"development", "test"}:
        return Principal("local-development", frozenset({"admin", "recruiter", "viewer"}), issuer="local")
    if mode != "oidc":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Authentication is not configured.")
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A valid OIDC bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    issuer = os.environ["OIDC_ISSUER_URL"]
    audience = os.getenv("OIDC_AUDIENCE")
    client_id = os.getenv("OIDC_CLIENT_ID")
    try:
        signing_key = _jwks_client(os.environ["OIDC_JWKS_URL"]).get_signing_key_from_jwt(credentials.credentials)
        claims = jwt.decode(
            credentials.credentials,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            audience=audience or None,
            options={"require": ["exp", "iat", "sub", "iss"], "verify_aud": bool(audience)},
            leeway=30,
        )
        # WorkOS writes its issuer with a trailing slash; the two forms name the same service.
        if not isinstance(claims["iss"], str) or claims["iss"].rstrip("/") != issuer.rstrip("/"):
            raise jwt.InvalidIssuerError("Unexpected issuer.")
    except (PyJWTError, PyJWKClientError, OSError, ValueError) as error:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "The OIDC token could not be verified.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    if client_id and claims.get("client_id") != client_id:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "The OIDC token was issued to a different application.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # WorkOS signs agent and widget tokens with the same key; only people may act here.
    if claims.get("sub_type") is not None or claims.get("sub_profile", "user") != "user":
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A personal sign-in is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "The OIDC token has no subject.")

    role_claim = os.getenv("OIDC_ROLE_CLAIM", "roles")
    raw_roles = claims.get(role_claim, [])
    if isinstance(raw_roles, str):
        roles = {value.strip().lower() for value in raw_roles.split(",") if value.strip()}
    elif isinstance(raw_roles, list):
        roles = {value.lower() for value in raw_roles if isinstance(value, str)}
    else:
        roles = set()

    required_groups = _csv_setting("OIDC_REQUIRED_GROUPS")
    raw_groups = claims.get(os.getenv("OIDC_GROUP_CLAIM", "groups"), [])
    groups = {value.lower() for value in raw_groups if isinstance(value, str)} if isinstance(raw_groups, list) else set()
    if required_groups and not required_groups.intersection(groups):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not in an authorized organization group.")

    allowed_domains = _csv_setting("OIDC_ALLOWED_EMAIL_DOMAINS")
    email = claims.get("email")
    if allowed_domains:
        domain = email.rsplit("@", 1)[-1].lower() if isinstance(email, str) and "@" in email else ""
        if domain not in allowed_domains or claims.get("email_verified") is not True:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "A verified organization email is required.")
    # API permissions are resolved from the application's tenant membership, not
    # from a role claim that may be stale or shared across organizations.
    return Principal(
        subject,
        frozenset(roles),
        email if isinstance(email, str) else None,
        email_verified=claims.get("email_verified") is True,
        issuer=issuer,
    )


def require_recruiter(principal: Principal = Depends(current_principal)) -> Principal:
    if not principal.roles.intersection({"recruiter", "admin"}):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Recruiter access is required.")
    return principal


def require_viewer(principal: Principal = Depends(current_principal)) -> Principal:
    if not principal.roles.intersection({"viewer", "recruiter", "admin"}):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Organization access is required.")
    return principal


def require_admin(principal: Principal = Depends(current_principal)) -> Principal:
    if "admin" not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access is required.")
    return principal
