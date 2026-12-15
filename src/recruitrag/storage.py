"""Organization-scoped persistence for encrypted screening runs and audit events."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


class ScreeningRun(Base):
    __tablename__ = "screening_runs"

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(128), index=True)
    created_by: Mapped[str] = mapped_column(String(255), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    job_title: Mapped[str] = mapped_column(String(500))
    backend: Mapped[str] = mapped_column(String(40))
    blind: Mapped[bool] = mapped_column(Boolean)
    external_ai: Mapped[bool] = mapped_column(Boolean)
    candidate_count: Mapped[int] = mapped_column(Integer)
    payload_encrypted: Mapped[str] = mapped_column(Text)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    event_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(128), index=True)
    actor_sub: Mapped[str] = mapped_column(String(255), index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class RunStore:
    def __init__(self, database_url: str, organization_id: str = "default") -> None:
        connect_args: dict[str, Any] = {}
        engine_options: dict[str, Any] = {"pool_pre_ping": True}
        if database_url in {"sqlite://", "sqlite:///:memory:"}:
            connect_args["check_same_thread"] = False
            engine_options["poolclass"] = StaticPool
        elif database_url.startswith("sqlite:"):
            connect_args["check_same_thread"] = False
        if database_url.startswith("postgres://"):
            database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
        elif database_url.startswith("postgresql://"):
            database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

        self.organization_id = organization_id
        self.engine = create_engine(database_url, connect_args=connect_args, **engine_options)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    def create_schema(self) -> None:
        Base.metadata.create_all(self.engine)

    def check(self) -> None:
        with self._sessions() as session:
            session.execute(select(1))

    def create_run(
        self,
        *,
        run_id: str,
        actor_sub: str,
        job_title: str,
        backend: str,
        blind: bool,
        external_ai: bool,
        candidate_count: int,
        payload_encrypted: str,
        retention_days: int,
    ) -> None:
        self.purge_expired()
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            session.add(
                ScreeningRun(
                    run_id=run_id,
                    organization_id=self.organization_id,
                    created_by=actor_sub,
                    created_at=now,
                    expires_at=now + timedelta(days=retention_days),
                    job_title=job_title,
                    backend=backend,
                    blind=blind,
                    external_ai=external_ai,
                    candidate_count=candidate_count,
                    payload_encrypted=payload_encrypted,
                )
            )
            self._add_event(session, actor_sub, "screening.created", run_id, {"candidate_count": candidate_count})

    def get_run(self, run_id: str, actor_sub: str) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            run = session.scalar(
                select(ScreeningRun).where(
                    ScreeningRun.run_id == run_id,
                    ScreeningRun.organization_id == self.organization_id,
                )
            )
            if run is None:
                return None
            if self._is_expired(run, now):
                session.delete(run)
                self._add_event(session, actor_sub, "screening.expired", run_id, {})
                return None
            self._add_event(session, actor_sub, "screening.viewed", run_id, {})
            return self._run_dict(run)

    def list_runs(self, actor_sub: str, limit: int = 50) -> list[dict[str, Any]]:
        self.purge_expired()
        with self._sessions.begin() as session:
            runs = session.scalars(
                select(ScreeningRun)
                .where(ScreeningRun.organization_id == self.organization_id)
                .order_by(ScreeningRun.created_at.desc())
                .limit(max(1, min(limit, 100)))
            ).all()
            self._add_event(session, actor_sub, "screening.listed", None, {"count": len(runs)})
            return [
                {
                    "run_id": run.run_id,
                    "job_title": run.job_title,
                    "created_at": run.created_at.isoformat(),
                    "candidate_count": run.candidate_count,
                    "backend": run.backend,
                    "expires_at": run.expires_at.isoformat(),
                }
                for run in runs
            ]

    def update_payload(self, run_id: str, actor_sub: str, payload_encrypted: str) -> bool:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            run = session.scalar(
                select(ScreeningRun).where(
                    ScreeningRun.run_id == run_id,
                    ScreeningRun.organization_id == self.organization_id,
                )
            )
            if run is None or self._is_expired(run, now):
                if run is not None:
                    session.delete(run)
                return False
            run.payload_encrypted = payload_encrypted
            self._add_event(session, actor_sub, "screening.chat", run_id, {})
            return True

    def record_identity_reveal(self, run_id: str, actor_sub: str) -> bool:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            run = session.scalar(
                select(ScreeningRun).where(
                    ScreeningRun.run_id == run_id,
                    ScreeningRun.organization_id == self.organization_id,
                )
            )
            if run is None or self._is_expired(run, now):
                if run is not None:
                    session.delete(run)
                return False
            self._add_event(session, actor_sub, "identity.revealed", run_id, {})
            return True

    def purge_expired(self) -> int:
        now = datetime.now(timezone.utc)
        with self._sessions.begin() as session:
            expired_runs = session.scalars(
                select(ScreeningRun).where(
                    ScreeningRun.organization_id == self.organization_id,
                    ScreeningRun.expires_at <= now,
                )
            ).all()
            for run in expired_runs:
                self._add_event(session, "system:retention", "screening.expired", run.run_id, {})
                session.delete(run)
            return len(expired_runs)

    def list_audit_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._sessions() as session:
            events = session.scalars(
                select(AuditEvent)
                .where(AuditEvent.organization_id == self.organization_id)
                .order_by(AuditEvent.occurred_at.desc())
                .limit(max(1, min(limit, 500)))
            ).all()
            return [
                {
                    "event_id": event.event_id,
                    "actor_sub": event.actor_sub,
                    "event_type": event.event_type,
                    "run_id": event.run_id,
                    "occurred_at": event.occurred_at.isoformat(),
                    "details": event.details,
                }
                for event in events
            ]

    @staticmethod
    def _is_expired(run: ScreeningRun, now: datetime) -> bool:
        expires_at = run.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at <= now

    def _add_event(self, session, actor_sub: str, event_type: str, run_id: str | None, details: dict[str, Any]) -> None:
        session.add(
            AuditEvent(
                event_id=uuid.uuid4().hex,
                organization_id=self.organization_id,
                actor_sub=actor_sub,
                event_type=event_type,
                run_id=run_id,
                occurred_at=datetime.now(timezone.utc),
                details=details,
            )
        )

    @staticmethod
    def _run_dict(run: ScreeningRun) -> dict[str, Any]:
        return {
            "run_id": run.run_id,
            "created_by": run.created_by,
            "created_at": run.created_at.isoformat(),
            "expires_at": run.expires_at.isoformat(),
            "job_title": run.job_title,
            "backend": run.backend,
            "blind": run.blind,
            "external_ai": run.external_ai,
            "candidate_count": run.candidate_count,
            "payload_encrypted": run.payload_encrypted,
        }


def store_from_environment() -> RunStore:
    url = os.getenv("DATABASE_URL", "sqlite:///./recruitrag-v2.db")
    organization_id = os.getenv("ORGANIZATION_ID", "default")
    return RunStore(url, organization_id)
