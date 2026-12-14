"""FastAPI service. Run with: uvicorn recruitrag.api:app --reload"""

from __future__ import annotations

import uuid

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from .agent import RecruiterAgent
from .llm import get_llm
from .parsing import read_bytes
from .pipeline import screen
from .report import rows

app = FastAPI(title="RecruitRAG", version="0.1.0", description="Explainable, privacy-aware resume screening")
_SESSIONS: dict[str, RecruiterAgent] = {}
_MAX_SESSIONS = 50
_MAX_FILES = 200
_MAX_BYTES = 5 * 1024 * 1024


class ChatRequest(BaseModel):
    session_id: str
    question: str


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "llm": get_llm() is not None}


@app.post("/screen")
async def screen_endpoint(
    job_description: str = Form(..., description="Job description text"),
    resumes: list[UploadFile] = File(..., description="Resumes: pdf, docx, txt or md"),
    blind: bool = Form(True),
    offline: bool = Form(False),
) -> dict:
    if len(resumes) > _MAX_FILES:
        raise HTTPException(413, f"At most {_MAX_FILES} resumes per request")
    docs: dict[str, str] = {}
    for f in resumes:
        data = await f.read()
        if len(data) > _MAX_BYTES:
            raise HTTPException(413, f"{f.filename} is larger than {_MAX_BYTES // 1024 // 1024} MB")
        try:
            name = (f.filename or "resume").rsplit(".", 1)[0]
            docs[name] = read_bytes(f.filename or "resume.txt", data)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    llm = None if offline else get_llm()
    try:
        result = screen(job_description, docs, backend="tfidf" if offline else None, llm=llm, blind=blind)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if len(_SESSIONS) >= _MAX_SESSIONS:
        _SESSIONS.pop(next(iter(_SESSIONS)))
    sid = uuid.uuid4().hex
    _SESSIONS[sid] = RecruiterAgent(result, llm=llm)
    return {
        "session_id": sid,
        "job_title": result.job_title,
        "backend": result.backend,
        "notes": result.notes,
        "ranking": rows(result),
        "details": {s.candidate_id: s.to_dict() for s in result.scores},
    }


@app.post("/chat")
def chat(req: ChatRequest) -> dict:
    agent = _SESSIONS.get(req.session_id)
    if agent is None:
        raise HTTPException(404, "Unknown session_id. Call /screen first.")
    return {"answer": agent.ask(req.question)}
