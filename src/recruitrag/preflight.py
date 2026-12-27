"""Check a production setup and explain what is missing.

    docker compose exec api python -m recruitrag.preflight
    docker compose exec api python -m recruitrag.preflight --test-email you@yourcompany.com
"""

from __future__ import annotations

import argparse
import json
import os
import smtplib
import urllib.request
from email.message import EmailMessage
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import alerts, health, mailer
from .auth import validate_auth_configuration
from .settings import validate_public_url
from .storage import RunStore, store_from_environment

OK, WARN, FAIL = "OK", "WARN", "FAIL"
Result = tuple[str, str, str]


def _set(name: str) -> bool:
    return bool(os.getenv(name, "").strip())


def check_settings() -> list[Result]:
    results: list[Result] = []
    if os.getenv("RECRUITRAG_ENV", "development").lower() in {"development", "test"}:
        results.append((FAIL, "Mode", "RECRUITRAG_ENV is a development setting, so sign-in checks are off."))
    for name, check in (("Sign-in and encryption settings", validate_auth_configuration),
                        ("Public address", validate_public_url)):
        try:
            check()
        except RuntimeError as error:
            results.append((FAIL, name, str(error)))
        else:
            results.append((OK, name, os.getenv("RECRUITRAG_WEB_URL", "") if name == "Public address" else "Complete."))
    if not _set("OIDC_ALLOWED_EMAIL_DOMAINS"):
        results.append((WARN, "Who can sign up", "Anyone with a verified email can create an organization. "
                        "Set OIDC_ALLOWED_EMAIL_DOMAINS to limit sign-in during a private pilot."))
    if not _set("STRIPE_SECRET_KEY"):
        results.append((WARN, "Billing", "Stripe is not connected, so customers cannot subscribe."))
    elif not _set("STRIPE_WEBHOOK_SECRET"):
        results.append((FAIL, "Billing", "STRIPE_WEBHOOK_SECRET is missing, so payments would never activate a plan."))
    elif "_test_" in os.environ["STRIPE_SECRET_KEY"]:
        results.append((WARN, "Billing", "Stripe is in test mode, so no real payments are taken."))
    else:
        results.append((OK, "Billing", "Stripe is in live mode."))
    if not alerts.configured():
        results.append((WARN, "Alerts", "Nobody is told when something breaks. Set ALERT_EMAIL or ALERT_WEBHOOK_URL."))
    if not _set("BACKUP_REMOTE"):
        results.append((WARN, "Off-site backups", "Backups stay on this server and would be lost with it. Set BACKUP_REMOTE."))
    return results


def check_database(store: RunStore) -> list[Result]:
    try:
        with store.engine.connect() as connection:
            if store.engine.dialect.name != "postgresql":
                return [(FAIL, "Database", "Production needs PostgreSQL.")]
            too_powerful = connection.scalar(text(
                "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"))
            version = connection.scalar(text("SELECT version_num FROM alembic_version"))
    except SQLAlchemyError as error:
        return [(FAIL, "Database", f"Could not be read ({type(error).__name__}).")]
    results: list[Result] = []
    if too_powerful:
        results.append((FAIL, "Database role", "The app's database user can read across customers. Use recruitrag_app."))
    if Path("alembic.ini").exists():
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        if version != head:
            results.append((FAIL, "Database version", f"At {version}, but this release needs {head}. Run the migrations."))
    return results or [(OK, "Database", "Up to date, with a restricted user.")]


def check_sign_in() -> Result:
    url = os.getenv("OIDC_JWKS_URL", "")
    try:
        if not url.startswith("https://"):
            raise ValueError("not https")
        with urllib.request.urlopen(url, timeout=10) as response:
            if not json.load(response).get("keys"):
                raise ValueError("no keys")
    except (OSError, ValueError, AttributeError) as error:
        return FAIL, "Sign-in service", f"Its signing keys could not be loaded ({type(error).__name__}). Check WORKOS_CLIENT_ID."
    return OK, "Sign-in service", "Reachable, and its signing keys loaded."


def check_email(test_address: str | None) -> Result:
    if not mailer.email_configured():
        return FAIL, "Email", "SMTP_HOST and SMTP_FROM are not set, so candidates would never hear back."
    if os.getenv("SMTP_PORT", "").strip() == "465":
        return FAIL, "Email", "Port 465 is not supported. Use your provider's STARTTLS port, usually 587."
    try:
        with mailer.connection() as smtp:
            if not test_address:
                return OK, "Email", "Connected and signed in. Add --test-email to send a real message."
            message = EmailMessage()
            message["From"], message["To"] = os.environ["SMTP_FROM"], test_address
            message["Subject"] = "RecruitRAG test email"
            message.set_content("Email from RecruitRAG works. Check that this did not land in spam.")
            smtp.send_message(message)
    except (OSError, ValueError, smtplib.SMTPException) as error:
        return FAIL, "Email", f"The mail server refused the connection or sign-in ({type(error).__name__})."
    return OK, "Email", "Test message sent. Check that it reached the inbox and not spam."


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a production setup.")
    parser.add_argument("--test-email", metavar="ADDRESS", help="also send one test message")
    args = parser.parse_args()
    results = check_settings()
    try:
        store = store_from_environment()
    except (RuntimeError, ValueError, SQLAlchemyError) as error:
        results.append((FAIL, "Database", f"DATABASE_URL is not usable ({type(error).__name__})."))
    else:
        results += check_database(store)
        names = {"worker": "Background work is more than 15 minutes late. Check the worker service.",
                 "backup": "No recent backup. Check the backup service's log."}
        results += [(FAIL, name.title(), names[name]) for name in health.problems(store) if name in names]
        store.engine.dispose()
    results += [check_sign_in(), check_email(args.test_email)]
    for level, name, message in results:
        print(f"{level:5} {name}: {message}")
    failures = sum(level == FAIL for level, _, _ in results)
    print(f"\n{failures} to fix before going live." if failures else "\nReady. Read any WARN lines before inviting customers.")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
