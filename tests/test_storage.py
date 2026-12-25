from cryptography.fernet import Fernet
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from recruitrag.privacy import protect_payload, unprotect_payload
from recruitrag.storage import AuditEvent, RunStore, ScreeningRun


def test_clean_sqlite_migration_round_trip():
    with TemporaryDirectory() as directory:
        database_path = Path(directory) / "migration-test.db"
        config = Config("alembic.ini")
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
        previous = os.environ.get("MIGRATION_DATABASE_URL")
        os.environ["MIGRATION_DATABASE_URL"] = f"sqlite:///{database_path}"
        try:
            command.upgrade(config, "head")
            command.downgrade(config, "base")
            command.upgrade(config, "head")
        finally:
            if previous is None:
                os.environ.pop("MIGRATION_DATABASE_URL", None)
            else:
                os.environ["MIGRATION_DATABASE_URL"] = previous


def test_runs_persist_encrypted_payload_and_audit_identity_reveals():
    store = RunStore("sqlite:///:memory:", organization_id="example")
    store.create_schema()
    payload = {
        "job_description": "Role",
        "redacted_documents": {"candidate_1234abcd": "Built APIs"},
        "requirements": [{"text": "Python", "kind": "must", "skills": ["python"]}],
        "min_years": 0,
        "result": {"ranking": []},
        "identities": {"candidate_1234abcd": {"name": "Jane Doe", "email": "jane@example.com"}},
        "conversation": [],
    }
    key = Fernet.generate_key().decode("ascii")
    encrypted = protect_payload(payload, key)

    store.create_run(
        run_id="a" * 32,
        actor_sub="recruiter-1",
        job_title="Engineer",
        backend="tfidf",
        blind=True,
        external_ai=False,
        candidate_count=1,
        payload_encrypted=encrypted,
        retention_days=30,
    )

    run = store.get_run("a" * 32, "recruiter-2")
    assert run is not None
    assert "payload_encrypted" in run
    assert "Jane Doe" not in run["payload_encrypted"]
    assert unprotect_payload(run["payload_encrypted"], key) == payload
    assert store.record_identity_reveal("a" * 32, "recruiter-2")
    events = store.list_audit_events()
    assert [event["event_type"] for event in events[:2]] == ["identity.revealed", "screening.viewed"]

    with store._sessions() as session:
        stored_payload = session.scalar(select(ScreeningRun.payload_encrypted))
        assert stored_payload == encrypted
        assert session.scalar(select(AuditEvent.event_type).where(AuditEvent.event_type == "identity.revealed"))


def test_expired_runs_are_not_returned():
    store = RunStore("sqlite:///:memory:")
    store.create_schema()
    store.create_run(
        run_id="b" * 32,
        actor_sub="recruiter-1",
        job_title="Engineer",
        backend="tfidf",
        blind=True,
        external_ai=False,
        candidate_count=1,
        payload_encrypted="dev:{}",
        retention_days=0,
    )

    assert store.get_run("b" * 32, "recruiter-1") is None
