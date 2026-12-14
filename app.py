"""Streamlit UI. Run with: streamlit run app.py"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from recruitrag.agent import RecruiterAgent
from recruitrag.llm import get_llm
from recruitrag.parsing import read_bytes
from recruitrag.pipeline import screen
from recruitrag.report import rows, to_html

DATA = Path(__file__).parent / "data"
st.set_page_config(page_title="RecruitRAG", page_icon="🧭", layout="wide")
st.title("RecruitRAG")
st.caption("Explainable, privacy-aware resume screening with retrieval and an agent. Scores support a human decision; they do not make it.")

with st.sidebar:
    st.header("Settings")
    blind = st.toggle("Blind screening (redact names, contact, links)", value=True)
    offline = st.toggle("Offline mode (no API calls)", value=get_llm() is None, disabled=get_llm() is None)
    use_sample = st.toggle("Use sample data", value=True)
    st.caption("Set OPENAI_API_KEY to enable semantic embeddings and the LLM agent." if get_llm() is None else "OpenAI key detected.")

jd_default = (DATA / "job_description.txt").read_text(encoding="utf-8") if use_sample else ""
jd = st.text_area("Job description", value=jd_default, height=260, help="Put hard requirements as bullets under 'Requirements', optional ones under 'Nice to have'.")
files = st.file_uploader("Resumes (pdf, docx, txt, md)", type=["pdf", "docx", "txt", "md"], accept_multiple_files=True)

if st.button("Screen candidates", type="primary"):
    docs: dict[str, str] = {}
    if files:
        for f in files:
            try:
                docs[Path(f.name).stem] = read_bytes(f.name, f.getvalue())
            except Exception as e:  # noqa: BLE001 - show any parse problem to the user
                st.warning(f"Could not read {f.name}: {e}")
    elif use_sample:
        from recruitrag.parsing import load_folder

        docs = load_folder(DATA / "resumes")
    if not docs or not jd.strip():
        st.error("Add a job description and at least one resume.")
    else:
        llm = None if offline else get_llm()
        try:
            res = screen(jd, docs, backend="tfidf" if offline else None, llm=llm, blind=blind)
        except ValueError as e:
            st.error(str(e))
        else:
            st.session_state["result"] = res
            st.session_state["agent"] = RecruiterAgent(res, llm=llm)
            st.session_state["chat"] = []

res = st.session_state.get("result")
if res:
    st.subheader(f"Ranking: {res.job_title}")
    for n in res.notes:
        st.info(n)
    df = pd.DataFrame(rows(res))
    st.dataframe(df[["rank", "candidate", "score", "tier", "must_have", "nice_to_have", "years_experience", "missing_must_have_skills"]], hide_index=True)
    c1, c2 = st.columns(2)
    c1.download_button("Download CSV", df.to_csv(index=False), "ranking.csv", "text/csv")
    c2.download_button("Download HTML report", to_html(res), "report.html", "text/html")

    st.subheader("Why each candidate ranked where they did")
    for s in res.scores:
        with st.expander(f"#{res.scores.index(s) + 1}  {s.candidate_id} — {s.total:.0%} ({s.tier})"):
            st.write(s.summary)
            st.progress(min(1.0, s.total))
            a, b = st.columns(2)
            a.markdown("**Strengths**\n\n" + ("\n".join(f"- {x}" for x in s.strengths) or "- none"))
            b.markdown("**Gaps**\n\n" + ("\n".join(f"- {x}" for x in s.gaps) or "- none"))

    st.subheader("Ask the recruiter agent")
    for role, text in st.session_state.get("chat", []):
        st.chat_message(role).write(text)
    if q := st.chat_input("e.g. top 3 · why aisha_rahman · compare aisha_rahman and zainab_ali · who has langgraph"):
        answer = st.session_state["agent"].ask(q)
        st.session_state["chat"] += [("user", q), ("assistant", answer)]
        st.rerun()
