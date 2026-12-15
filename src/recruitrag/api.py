"""Organization-scoped FastAPI service for on-demand screening."""

from __future__ import annotations

import os
import uuid
from pathlib import PurePosixPath
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from .agent import RecruiterAgent
from .auth import Principal, require_admin, require_recruiter, require_viewer, validate_auth_configuration
from .llm import get_llm
from .models import Requirement
from .parsing import MAX_TOTAL_UPLOAD_BYTES, MAX_UPLOAD_BYTES, read_bytes
from .pipeline import ScreeningResult, screen
from .privacy import protect_payload, unprotect_payload
from .report import rows
from .storage import RunStore, store_from_environment

MAX_FILES = 50
MAX_JOB_DESCRIPTION_CHARS = 50_000
DEFAULT_RETENTION_DAYS = 90


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=32)
    question: str = Field(min_length=1, max_length=2_000)


def _production_settings() -> bool:
    environment = os.getenv("RECRUITRAG_ENV", "development").lower()
    validate_auth_configuration()
    production = environment not in {"development", "test"}
    if production:
        database_url = os.getenv("DATABASE_URL", "")
        if not database_url.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
            raise RuntimeError("Non-development deployments require DATABASE_URL to point to PostgreSQL.")
        if os.getenv("RECRUITRAG_AUTH_MODE", "").lower() != "oidc":
            raise RuntimeError("Non-development deployments require OIDC authentication.")
    return production


def _public_result(result: ScreeningResult) -> dict[str, Any]:
    return {
        "job_title": result.job_title,
        "backend": result.backend,
        "blind": result.blind,
        "notes": result.notes,
        "ranking": rows(result),
        "details": {score.candidate_id: score.to_dict() for score in result.scores},
    }


def _safe_upload_name(filename: str | None, position: int) -> str:
    raw_name = (filename or f"resume_{position}.txt").replace("\\", "/").split("/")[-1]
    stem = PurePosixPath(raw_name).stem.strip()
    return stem[:100] or f"resume_{position}"


def _requirements_data(result: ScreeningResult) -> list[dict[str, Any]]:
    return [{"text": requirement.text, "kind": requirement.kind, "skills": requirement.skills} for requirement in result.requirements]


def create_app(store: RunStore | None = None) -> FastAPI:
    production = _production_settings()
    run_store = store or store_from_environment()
    if not production:
        run_store.create_schema()

    app = FastAPI(
        title="RecruitRAG",
        version="0.2.0",
        description="Human-reviewed, evidence-based resume screening for a single organization.",
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    app.state.store = run_store

    @app.get("/health")
    def health(request: Request) -> dict[str, str]:
        try:
            request.app.state.store.check()
        except SQLAlchemyError as error:
            raise HTTPException(503, "The screening database is unavailable.") from error
        return {"status": "ok"}

    @app.get("/runs")
    def list_runs(
        request: Request,
        principal: Principal = Depends(require_viewer),
    ) -> list[dict[str, Any]]:
        return request.app.state.store.list_runs(principal.subject)

    @app.get("/runs/{run_id}")
    def get_run(
        run_id: str,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_viewer),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        run = request.app.state.store.get_run(run_id, principal.subject)
        if run is None:
            raise HTTPException(404, "Screening run not found or expired.")
        payload = _unprotect_run(run)
        return payload["result"] | {
            "session_id": run["run_id"],
            "created_at": run["created_at"],
            "expires_at": run["expires_at"],
        }

    @app.post("/screen")
    def screen_endpoint(
        request: Request,
        job_description: str = Form(..., description="Job description text"),
        resumes: list[UploadFile] = File(..., description="Resumes: pdf, docx, txt or md"),
        blind: bool = Form(True),
        offline: bool = Form(True),
        principal: Principal = Depends(require_recruiter),
    ) -> dict[str, Any]:
        if not job_description.strip():
            raise HTTPException(400, "A job description is required.")
        if len(job_description) > MAX_JOB_DESCRIPTION_CHARS:
            raise HTTPException(413, "The job description exceeds the 50,000-character limit.")
        if not resumes:
            raise HTTPException(400, "Upload at least one resume.")
        if len(resumes) > MAX_FILES:
            raise HTTPException(413, f"At most {MAX_FILES} resumes are allowed per screening run.")
        if production and not blind:
            raise HTTPException(400, "Blind screening is required in production.")
        retention_days = int(os.getenv("RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS)))
        if retention_days < 1 or retention_days > 3_650:
            raise HTTPException(500, "RETENTION_DAYS must be between 1 and 3650.")

        external_ai_enabled = os.getenv("ALLOW_EXTERNAL_AI", "false").strip().lower() in {"1", "true", "yes"}
        if not offline and not external_ai_enabled:
            raise HTTPException(403, "External AI processing is disabled by the organization administrator.")

        docs: dict[str, str] = {}
        total_bytes = 0
        for position, upload in enumerate(resumes, 1):
            data = upload.file.read(MAX_UPLOAD_BYTES + 1)
            total_bytes += len(data)
            if len(data) > MAX_UPLOAD_BYTES:
                limit_mb = MAX_UPLOAD_BYTES // 1024 // 1024
                raise HTTPException(413, f"{upload.filename or 'Resume'} exceeds the {limit_mb} MB file limit.")
            if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                limit_mb = MAX_TOTAL_UPLOAD_BYTES // 1024 // 1024
                raise HTTPException(413, f"The total upload exceeds the {limit_mb} MB request limit.")
            name = _safe_upload_name(upload.filename, position)
            if name in docs:
                name = f"{name}_{position}"
            try:
                docs[name] = read_bytes(upload.filename or f"resume_{position}.txt", data)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error

        llm = None if offline else get_llm()
        try:
            result = screen(job_description, docs, backend="tfidf" if offline else None, llm=llm, blind=blind)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

        run_id = uuid.uuid4().hex
        public_result = _public_result(result)
        redacted_documents = {candidate_id: candidate.text for candidate_id, candidate in result.candidates.items()}
        identities = {candidate_id: candidate.contact for candidate_id, candidate in result.candidates.items()}
        protected_payload = protect_payload(
            {
                "job_description": job_description,
                "redacted_documents": redacted_documents,
                "requirements": _requirements_data(result),
                "min_years": result.min_years,
                "result": public_result,
                "identities": identities,
                "conversation": [],
            }
        )
        request.app.state.store.create_run(
            run_id=run_id,
            actor_sub=principal.subject,
            job_title=result.job_title,
            backend=result.backend,
            blind=result.blind,
            external_ai=not offline and llm is not None,
            candidate_count=len(redacted_documents),
            payload_encrypted=protected_payload,
            retention_days=retention_days,
        )
        return {"session_id": run_id, **public_result}

    @app.get("/runs/{run_id}/identities")
    def get_identities(
        run_id: str,
        request: Request,
        response: Response,
        principal: Principal = Depends(require_recruiter),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        run = request.app.state.store.get_run(run_id, principal.subject)
        if run is None:
            raise HTTPException(404, "Screening run not found or expired.")
        try:
            payload = _unprotect_run(run)
        except (RuntimeError, ValueError) as error:
            raise HTTPException(503, str(error)) from error
        if not request.app.state.store.record_identity_reveal(run_id, principal.subject):
            raise HTTPException(404, "Screening run not found or expired.")
        return {"available": True, "identities": payload["identities"]}

    @app.post("/chat")
    def chat(
        req: ChatRequest,
        request: Request,
        principal: Principal = Depends(require_recruiter),
    ) -> dict[str, str]:
        run = request.app.state.store.get_run(req.session_id, principal.subject)
        if run is None:
            raise HTTPException(404, "Screening run not found or expired.")

        payload = _unprotect_run(run)
        requirements = [Requirement(**item) for item in payload["requirements"]]
        result = screen(
            payload["job_description"],
            payload["redacted_documents"],
            backend=run["backend"],
            llm=None,
            blind=False,
            requirements_override=requirements,
            min_years_override=payload["min_years"],
        )
        llm = get_llm() if run["external_ai"] else None
        agent = RecruiterAgent(result, llm=llm)
        if llm is not None:
            agent.history.extend(payload["conversation"])
        answer = agent.ask(req.question)
        if llm is not None:
            payload["conversation"] = agent.history[1:]
            if not request.app.state.store.update_payload(
                req.session_id,
                principal.subject,
                protect_payload(payload),
            ):
                raise HTTPException(404, "Screening run not found or expired.")
        return {"answer": answer}

    @app.get("/admin/audit")
    def audit_events(
        request: Request,
        response: Response,
        limit: int = 100,
        _: Principal = Depends(require_admin),
    ) -> list[dict[str, Any]]:
        response.headers["Cache-Control"] = "no-store"
        return request.app.state.store.list_audit_events(limit)

    return app


def _unprotect_run(run: dict[str, Any]) -> dict[str, Any]:
    try:
        return unprotect_payload(run["payload_encrypted"])
    except (RuntimeError, ValueError) as error:
        raise HTTPException(503, str(error)) from error


app = create_app()
