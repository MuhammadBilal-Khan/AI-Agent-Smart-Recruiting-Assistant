"""RecruitRAG recruiter workspace. Run with: streamlit run app.py"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from recruitrag.agent import RecruiterAgent
from recruitrag.llm import get_llm
from recruitrag.models import Requirement
from recruitrag.parsing import MAX_TOTAL_UPLOAD_BYTES, MAX_UPLOAD_BYTES, load_folder, read_bytes
from recruitrag.pipeline import ScreeningResult, screen
from recruitrag.privacy import protect_payload, unprotect_payload
from recruitrag.report import csv_safe, rows, to_html
from recruitrag.storage import RunStore, store_from_environment

DATA = Path(__file__).parent / "data"
IS_PRODUCTION = os.getenv("RECRUITRAG_ENV", "development").lower() not in {"development", "test"}
MAX_CANDIDATES = 50

st.set_page_config(page_title="RecruitRAG | Hiring workspace", page_icon="R", layout="wide")
st.markdown(
    """
    <style>
    :root { --ink:#15263b; --muted:#60738a; --accent:#176b61; --line:#dce5ed; }
    .stApp { background:linear-gradient(180deg,#f3f8f7 0,#f6f8fb 340px,#f6f8fb 100%); color:var(--ink); }
    .block-container { max-width:1420px; padding-top:2.1rem; padding-bottom:3rem; }
    [data-testid="stSidebar"] { background:#102a38; }
    [data-testid="stSidebar"] * { color:#edf5f5; }
    .hero { border-radius:24px; padding:2rem 2.2rem; margin-bottom:1.2rem;
      background:linear-gradient(115deg,#103746 0%,#176b61 58%,#2d8d78 100%);
      color:white; box-shadow:0 18px 48px rgba(18,53,64,.18); }
    .hero-kicker { color:#b8e4d8; font-size:.78rem; font-weight:700; letter-spacing:.14em; text-transform:uppercase; }
    .hero h1 { color:white; font-size:2.3rem; letter-spacing:-.04em; margin:.35rem 0; }
    .hero p { color:#e0f0eb; max-width:780px; margin:.25rem 0 0; }
    div[data-testid="stMetric"] { background:white; border:1px solid var(--line); border-radius:16px; padding:1rem 1.1rem; }
    div[data-testid="stMetricLabel"] { color:var(--muted); }
    div[data-testid="stExpander"] { background:white; border:1px solid var(--line); border-radius:14px; }
    div.stButton > button[kind="primary"] { background:#176b61; border:0; border-radius:10px; min-height:2.8rem; }
    .governance-note { border-left:4px solid #e1aa48; background:#fff8e9; padding:.8rem 1rem; border-radius:8px; }
    </style>
    <section class="hero">
      <div class="hero-kicker">Evidence-first hiring</div>
      <h1>RecruitRAG</h1>
      <p>Review candidate evidence against role requirements. Rankings are decision support only;
      every employment decision stays with a qualified human reviewer.</p>
    </section>
    """,
    unsafe_allow_html=True,
)


def _role_values(raw: Any) -> set[str]:
    if isinstance(raw, str):
        return {value.strip().lower() for value in raw.split(",") if value.strip()}
    if isinstance(raw, list):
        return {value.lower() for value in raw if isinstance(value, str)}
    return set()


def _current_identity() -> tuple[str, set[str]]:
    if not IS_PRODUCTION:
        return "local-development", {"admin", "recruiter"}

    encryption_key = os.getenv("DATA_ENCRYPTION_KEY", "")
    try:
        from cryptography.fernet import Fernet

        Fernet(encryption_key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        st.error("A valid DATA_ENCRYPTION_KEY is required in production.")
        st.stop()

    database_url = os.getenv("DATABASE_URL", "")
    if not database_url.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
        st.error("Production deployments require DATABASE_URL to point to PostgreSQL.")
        st.stop()

    auth_config = st.secrets.get("auth", {})
    if "oidc" not in auth_config:
        st.error("OIDC is required in production. Configure `.streamlit/secrets.toml` before starting the web app.")
        st.stop()
    cookie_secret = auth_config.get("cookie_secret", "")
    if not isinstance(cookie_secret, str) or len(cookie_secret) < 32 or "replace" in cookie_secret.lower():
        st.error("Set a unique, long Streamlit OIDC cookie secret in `.streamlit/secrets.toml`.")
        st.stop()
    if not st.user.is_logged_in:
        st.title("Sign in to your organization's recruiting workspace")
        st.button("Sign in with organization SSO", on_click=st.login, args=("oidc",), type="primary")
        st.stop()

    subject = st.user.get("sub")
    email = st.user.get("email")
    roles = _role_values(st.user.get(os.getenv("OIDC_ROLE_CLAIM", "roles")))
    allowed_domains = {value.strip().lower() for value in os.getenv("OIDC_ALLOWED_EMAIL_DOMAINS", "").split(",") if value.strip()}
    required_groups = {value.strip().lower() for value in os.getenv("OIDC_REQUIRED_GROUPS", "").split(",") if value.strip()}
    groups = _role_values(st.user.get(os.getenv("OIDC_GROUP_CLAIM", "groups")))
    if not allowed_domains and not required_groups:
        st.error("Configure OIDC_ALLOWED_EMAIL_DOMAINS or OIDC_REQUIRED_GROUPS for organization access.")
        st.stop()
    email_domain = email.rsplit("@", 1)[-1].lower() if isinstance(email, str) and "@" in email else ""
    if not isinstance(subject, str) or not subject:
        st.error("Your identity provider did not return a subject claim.")
        st.stop()
    if allowed_domains and (email_domain not in allowed_domains or st.user.get("email_verified") is not True):
        st.error("A verified organization email is required to access this workspace.")
        st.stop()
    if required_groups and not required_groups.intersection(groups):
        st.error("Your account is not a member of an authorized organization group.")
        st.stop()
    if not roles.intersection({"admin", "recruiter"}):
        st.error("Your account does not have the recruiter or administrator role.")
        st.stop()
    return subject, roles


@st.cache_resource
def _store() -> RunStore:
    store = store_from_environment()
    if not IS_PRODUCTION:
        store.create_schema()
    else:
        store.check()
    return store


def _requirements_data(result: ScreeningResult) -> list[dict[str, Any]]:
    return [{"text": requirement.text, "kind": requirement.kind, "skills": requirement.skills} for requirement in result.requirements]


def _restore_run(run: dict[str, Any]) -> ScreeningResult:
    payload = unprotect_payload(run["payload_encrypted"])
    requirements = [Requirement(**item) for item in payload["requirements"]]
    restored = screen(
        payload["job_description"],
        payload["redacted_documents"],
        backend=run["backend"],
        blind=False,
        requirements_override=requirements,
        min_years_override=payload["min_years"],
    )
    restored.blind = run["blind"]
    if restored.blind:
        restored.notes.append("Blind screening on: saved text is redacted and candidate IDs are anonymous.")
    return restored


def _save_run(result: ScreeningResult, store: RunStore, subject: str, external_ai: bool) -> str:
    retention_days = int(os.getenv("RETENTION_DAYS", "90"))
    if retention_days < 1 or retention_days > 3_650:
        raise ValueError("RETENTION_DAYS must be between 1 and 3650.")
    run_id = uuid.uuid4().hex
    redacted_documents = {candidate_id: candidate.text for candidate_id, candidate in result.candidates.items()}
    public_result = {
        "job_title": result.job_title,
        "backend": result.backend,
        "blind": result.blind,
        "notes": result.notes,
        "ranking": rows(result),
        "details": {score.candidate_id: score.to_dict() for score in result.scores},
    }
    protected_payload = protect_payload(
        {
            "job_description": result.jd_text,
            "redacted_documents": redacted_documents,
            "requirements": _requirements_data(result),
            "min_years": result.min_years,
            "result": public_result,
            "identities": {candidate_id: candidate.contact for candidate_id, candidate in result.candidates.items()},
            "conversation": [],
        }
    )
    store.create_run(
        run_id=run_id,
        actor_sub=subject,
        job_title=result.job_title,
        backend=result.backend,
        blind=result.blind,
        external_ai=external_ai,
        candidate_count=len(redacted_documents),
        payload_encrypted=protected_payload,
        retention_days=retention_days,
    )
    return run_id


subject, roles = _current_identity()
try:
    store = _store()
except SQLAlchemyError as error:
    st.error(f"The recruiting database is unavailable: {error}")
    st.stop()

with st.sidebar:
    st.markdown("### Workspace")
    if not IS_PRODUCTION:
        st.warning("Local development mode — do not use real applicant data.")
    else:
        st.caption("Organization SSO verified")
    st.caption(f"Organization: `{store.organization_id}`")
    blind = st.toggle("Anonymous candidate IDs", value=True, disabled=IS_PRODUCTION)
    external_ai_allowed = os.getenv("ALLOW_EXTERNAL_AI", "false").strip().lower() in {"1", "true", "yes"}
    if external_ai_allowed:
        offline = st.toggle("Keep processing offline", value=True)
    else:
        offline = True
        st.caption("External AI is disabled by organization policy.")
    use_sample = st.toggle("Use synthetic demo data", value=not IS_PRODUCTION)
    st.caption("Applicant text is redacted before scoring. Production runs use encrypted persistence; local development is synthetic-only.")
    if IS_PRODUCTION and st.button("Sign out"):
        st.session_state.clear()
        st.logout()

st.markdown(
    f"<div class='governance-note'><b>Human review required.</b> Use candidate evidence as one input only. "
    f"Saved screening data expires after {os.getenv('RETENTION_DAYS', '90')} days.</div>",
    unsafe_allow_html=True,
)

screen_tab, review_tab, activity_tab, governance_tab = st.tabs(
    ["New screening", "Candidate review", "Saved runs", "Governance"]
)

with screen_tab:
    st.subheader("Set up a role")
    job_description = st.text_area(
        "Job description",
        value=(DATA / "job_description.txt").read_text(encoding="utf-8") if use_sample else "",
        height=220,
        help="Separate essential requirements from preferred qualifications. Avoid protected-attribute criteria.",
        placeholder="Paste the role description and list the essential requirements.",
    )
    uploaded_files = st.file_uploader(
        "Add resumes",
        type=["pdf", "docx", "txt", "md"],
        accept_multiple_files=True,
        help="Up to 50 files; 10 MB per file and 50 MB total. Scanned PDFs may need OCR before upload.",
    )
    if st.button("Analyze evidence", type="primary", use_container_width=True):
        documents: dict[str, str] = {}
        warnings: list[str] = []
        if uploaded_files:
            if len(uploaded_files) > MAX_CANDIDATES:
                st.error(f"Upload no more than {MAX_CANDIDATES} resumes at a time.")
                st.stop()
            total_upload_bytes = sum(uploaded.size for uploaded in uploaded_files)
            if total_upload_bytes > MAX_TOTAL_UPLOAD_BYTES:
                st.error(f"The total upload must not exceed {MAX_TOTAL_UPLOAD_BYTES // 1024 // 1024} MB.")
                st.stop()
            for position, uploaded in enumerate(uploaded_files, 1):
                if uploaded.size > MAX_UPLOAD_BYTES:
                    limit_mb = MAX_UPLOAD_BYTES // 1024 // 1024
                    warnings.append(f"{uploaded.name}: exceeds the {limit_mb} MB file limit.")
                    continue
                source_name = uploaded.name.replace("\\", "/").split("/")[-1]
                candidate_name = Path(source_name).stem[:100] or f"resume_{position}"
                if candidate_name in documents:
                    candidate_name = f"{candidate_name}_{position}"
                try:
                    documents[candidate_name] = read_bytes(uploaded.name, uploaded.getvalue())
                except ValueError as error:
                    warnings.append(f"{uploaded.name}: {error}")
        elif use_sample:
            documents = load_folder(DATA / "resumes")

        for warning in warnings:
            st.warning(warning)
        if not job_description.strip():
            st.error("Add a job description before starting a screening run.")
        elif not documents:
            st.error("Add at least one valid resume.")
        else:
            llm = None if offline else get_llm()
            try:
                result = screen(
                    job_description,
                    documents,
                    backend="tfidf" if offline else None,
                    llm=llm,
                    blind=blind,
                )
                run_id = _save_run(result, store, subject, external_ai=not offline and llm is not None)
            except (RuntimeError, ValueError) as error:
                st.error(str(error))
            except SQLAlchemyError as error:
                st.error(f"Could not safely persist this screening run: {error}")
            else:
                st.session_state["current_result"] = result
                st.session_state["current_run_id"] = run_id
                st.session_state["current_external_ai"] = not offline and llm is not None
                st.session_state["chat"] = []
                st.success(f"Analysis complete. Run ID: {run_id}")

with review_tab:
    result = st.session_state.get("current_result")
    if result is None:
        st.info("Start a screening run or load one from Saved runs.")
    else:
        st.subheader(result.job_title)
        st.caption(f"Run `{st.session_state.get('current_run_id', 'unsaved')}` · {result.backend} · blind review {'on' if result.blind else 'off'}")
        if result.notes:
            st.info(" ".join(result.notes))

        top = st.columns(4)
        top[0].metric("Applicants reviewed", len(result.scores))
        top[1].metric("Strong evidence", sum(score.tier == "Strong" for score in result.scores))
        top[2].metric("Partial evidence", sum(score.tier == "Possible" for score in result.scores))
        top[3].metric("Limited evidence", sum(score.tier == "Weak" for score in result.scores))

        frame = pd.DataFrame(rows(result))
        query = st.text_input("Filter anonymous candidate IDs", placeholder="e.g. candidate_00")
        if query:
            frame = frame[frame["candidate"].str.contains(query.strip(), case=False, na=False)]
        config: dict[str, Any] = {
            "candidate": st.column_config.TextColumn("Anonymous ID" if result.blind else "Candidate ID"),
            "score": st.column_config.ProgressColumn("Evidence fit", min_value=0, max_value=100, format="%d%%"),
            "missing_must_have_skills": st.column_config.TextColumn("Requirements needing review"),
            "summary": st.column_config.TextColumn("Summary"),
        }
        st.dataframe(
            frame[["rank", "candidate", "score", "must_have", "nice_to_have", "years_experience", "missing_must_have_skills"]],
            hide_index=True,
            use_container_width=True,
            column_config=config,
        )
        csv_data = frame.apply(lambda column: column.map(csv_safe)).to_csv(index=False).encode("utf-8")
        html_data = to_html(result).encode("utf-8")
        downloads = st.columns(2)
        downloads[0].download_button("Download CSV", csv_data, "screening-review.csv", "text/csv")
        downloads[1].download_button("Download HTML report", html_data, "screening-review.html", "text/html")

        candidate_ids = [score.candidate_id for score in result.scores]
        selected_id = st.selectbox("Review evidence for", candidate_ids)
        selected_score = next(score for score in result.scores if score.candidate_id == selected_id)
        candidate = result.candidates[selected_id]
        left, right = st.columns([1, 1])
        left.metric("Evidence fit", f"{selected_score.total:.0%}")
        left.write(selected_score.summary)
        right.metric("Experience estimate", f"{selected_score.years_experience:g} years")
        right.caption("Estimate from resume dates; verify with the candidate.")
        st.markdown("#### Requirement-by-requirement evidence")
        for match in selected_score.matches:
            with st.expander(f"{match.kind.title()} · {match.score:.0%} · {match.requirement}"):
                st.write(f"Skills found: {', '.join(match.skills_found) or 'none identified'}")
                st.write(f"Skills not identified: {', '.join(match.skills_missing) or 'none'}")
                st.write(f"Resume evidence: “{match.evidence}”" if match.evidence else "No supporting passage was identified.")
        st.markdown("#### Recruiter assistant")
        for role, message in st.session_state.get("chat", []):
            st.chat_message(role).write(message)
        question = st.chat_input("Ask about evidence, gaps, or compare anonymous IDs")
        if question:
            agent = RecruiterAgent(result, llm=get_llm() if st.session_state.get("current_external_ai") else None)
            answer = agent.ask(question)
            st.session_state["chat"] += [("user", question), ("assistant", answer)]
            st.rerun()

        if result.blind and roles.intersection({"admin", "recruiter"}):
            with st.expander("Restricted identity details — reveal only when needed"):
                st.warning("Identity details are not ranking evidence. Each reveal is written to the audit log.")
                active_run_id = st.session_state.get("current_run_id", "unsaved")
                reveal_key = f"revealed:{active_run_id}:{selected_id}"
                if st.button("Reveal identity for this candidate", key=f"reveal-button:{reveal_key}"):
                    try:
                        saved_run = store.get_run(active_run_id, subject) if active_run_id != "unsaved" else None
                        saved_payload = unprotect_payload(saved_run["payload_encrypted"]) if saved_run else {}
                        contact = saved_payload.get("identities", {}).get(selected_id) or candidate.contact
                        if contact:
                            if saved_run and not store.record_identity_reveal(active_run_id, subject):
                                raise ValueError("Screening run not found or expired.")
                            st.session_state[reveal_key] = contact
                        else:
                            st.info("Identity data is unavailable. It may not have been retained or encrypted.")
                    except (SQLAlchemyError, RuntimeError, ValueError) as error:
                        st.error(f"Could not reveal identity: {error}")
                contact = st.session_state.get(reveal_key)
                if contact:
                    st.write(f"Name: {contact.get('name') or 'not identified'}")
                    st.write(f"Email: {contact.get('email') or 'not identified'}")
                    st.write(f"Phone: {contact.get('phone') or 'not identified'}")
                    st.write(f"Links: {contact.get('links') or 'not identified'}")
                    st.write(f"Source file: {contact.get('source_file') or 'not available'}")

with activity_tab:
    st.subheader("Recent screening runs")
    try:
        saved_runs = store.list_runs(subject, limit=50)
    except SQLAlchemyError as error:
        st.error(f"Could not load saved runs: {error}")
        saved_runs = []
    if not saved_runs:
        st.info("No saved screening runs yet.")
    else:
        st.dataframe(pd.DataFrame(saved_runs), hide_index=True, use_container_width=True)
        run_options = {
            f"{item['job_title']} · {item['created_at'][:19]} · {item['candidate_count']} candidates": item["run_id"]
            for item in saved_runs
        }
        selected_run = st.selectbox("Choose a saved run to restore", list(run_options))
        if st.button("Load saved run"):
            try:
                saved = store.get_run(run_options[selected_run], subject)
                if saved is None:
                    st.error("That run has expired or is no longer available.")
                else:
                    st.session_state["current_result"] = _restore_run(saved)
                    st.session_state["current_run_id"] = saved["run_id"]
                    st.session_state["current_external_ai"] = saved["external_ai"]
                    st.session_state["chat"] = []
                    st.success("Saved run restored with anonymous, redacted resume text.")
            except (SQLAlchemyError, ValueError) as error:
                st.error(f"Could not restore the saved run: {error}")

with governance_tab:
    st.subheader("Privacy, fairness, and operational controls")
    st.markdown(
        """
        - Every ranking is advisory; RecruitRAG does not reject, shortlist, or hire applicants automatically.
        - Blind screening uses anonymous candidate IDs and redacts common identity signals before scoring.
        - Production screening payloads (including redacted resume text, criteria, evidence, and extracted identity details) are encrypted at rest; local development uses synthetic-only data.
        - Retention is configurable with `RETENTION_DAYS`; expired runs are removed when the store is accessed.
        - External AI is disabled unless an administrator opts in with `ALLOW_EXTERNAL_AI=true`; each run defaults to offline processing.
        - Names, locations, schools, employment gaps, and other indirect proxies can still introduce bias. Validate job criteria and independently review evidence.
        - Audit logs record access and screening activity. They do not contain resume text or candidate contact details.

        This is an organization-ready foundation, not a compliance certification. Before processing real applicants, configure SSO and PostgreSQL,
        obtain legal/privacy review for your jurisdiction, test representative documents and accessibility, and validate outcomes using a
        documented, job-related evaluation protocol.
        """
    )

if not IS_PRODUCTION:
    st.caption("Local development workspace · synthetic sample data only · no external AI calls by default")
