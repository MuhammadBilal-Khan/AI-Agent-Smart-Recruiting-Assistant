# RecruitRAG

**Explainable, privacy-aware resume screening with retrieval (RAG) and a tool-calling agent.**

Give it a job description and a folder of resumes. It ranks the candidates, shows *why* each one ranked where they did (with the resume passage that backs every claim), and lets a recruiter ask follow-up questions through an agent. Names, contact details, links and gender cues are redacted before scoring, so they cannot influence the ranking.

![Screening report](docs/report.png)

## Why this exists

Keyword filters reject good people for using different words, and black-box AI scores can't be audited. RecruitRAG aims for the middle: a score a recruiter can check, built from evidence in the resume, with identity signals removed.

## Features

- **Hybrid scoring**: skill coverage (taxonomy of ~55 skills with aliases and implications) combined with embedding retrieval of the best-matching resume passage for each requirement.
- **Explainable**: every strength links to a quoted resume snippet; every gap names the missing skill. Scores are broken into must-have, nice-to-have, overall fit and experience.
- **Blind screening** (on by default): name, email, phone, links, pronouns and lines like *Gender* or *Date of birth* are redacted before the scorer sees the text. Contact details are kept separately for the recruiter.
- **Recruiter agent**: ask "top 3", "why aisha_rahman", "compare A and B", "who has langgraph", "draft outreach for X". With an OpenAI key it uses real tool/function calling; without one, a rule-based router calls the same tools.
- **Works offline**: no API key needed (TF-IDF retrieval). Add `OPENAI_API_KEY` for semantic embeddings and the LLM agent.
- **Interfaces**: CLI, FastAPI service, Streamlit app, exports to CSV / JSON / Markdown / HTML.
- **Reads** PDF, DOCX, TXT and MD resumes.

## How it works

```
job description ──► requirement parser (must / nice-to-have, skills, min years)
                                   │
resumes ──► parse ─► extract contact ─► redact PII ─► skills + years ─► chunk ─► embed ─► vector index
                                   │                                                      │
                                   └──────────── per requirement: retrieve best passage ◄─┘
                                                              │
                                  hybrid score + evidence + gaps ─► ranking ─► reports / agent
```

Per requirement: `0.7 × skill coverage + 0.3 × retrieval evidence` (requirements phrased as alternatives, like "OpenAI API **or** Claude", are satisfied by any one). Per candidate:

```
total = 0.55 × must-have + 0.15 × nice-to-have + 0.20 × overall fit + 0.10 × experience
```

Tiers: **Strong** ≥ 72%, **Possible** ≥ 55%, otherwise **Weak** (a candidate missing over half the must-have skills is capped at Possible). The weights and thresholds are heuristics you can tune in `scoring.py`.

## Quick start

```bash
git clone https://github.com/MuhammadBilal-Khan/recruitrag.git
cd recruitrag
python -m venv .venv && source .venv/bin/activate
pip install -e ".[all]"

# Rank the sample resumes (offline, no API key)
recruitrag screen --jd data/job_description.txt --resumes data/resumes --offline --out out/
```

Example output (sample data):

| # | Candidate | Score | Tier | Missing must-have skills |
|---|---|---|---|---|
| 1 | aisha_rahman | 81% | Strong | none |
| 2 | mariam_khan | 67% | Possible | embeddings |
| 3 | zainab_ali | 63% | Possible | ai agents, tool calling |
| 4 | omar_siddiqui | 51% | Weak | rag, embeddings, vector database, ai agents, tool calling |
| 5 | hamza_tariq | 17% | Weak | python, rag, llm, … |
| 6 | imran_yousaf | 10% | Weak | python, rag, llm, … |

(The sample resumes are synthetic.)

### Ask the agent

```bash
recruitrag chat --jd data/job_description.txt --resumes data/resumes --offline
you> compare aisha_rahman and zainab_ali
you> who has langgraph
you> draft email to mariam_khan
```

### Web UI

```bash
streamlit run app.py
```

### API

```bash
uvicorn recruitrag.api:app --reload      # docs at http://localhost:8000/docs

curl -F job_description="$(cat data/job_description.txt)" \
     -F resumes=@data/resumes/aisha_rahman.txt -F resumes=@data/resumes/zainab_ali.txt \
     -F offline=true http://localhost:8000/screen
```

`POST /screen` returns a ranking, per-candidate details and a `session_id`; `POST /chat` with that id queries the agent.

### Docker

```bash
docker build -t recruitrag .
docker run -p 8000:8000 recruitrag
```

## Using OpenAI

```bash
export OPENAI_API_KEY=sk-...
recruitrag screen --jd data/job_description.txt --resumes data/resumes
```

With a key set, RecruitRAG uses OpenAI embeddings (`text-embedding-3-small`) for retrieval, an LLM to split the job description into atomic requirements, and the model's tool calling in `chat`. Only redacted text and scores are sent to the model; names and contact details never are. Override models with `RECRUITRAG_EMBED_MODEL` and `RECRUITRAG_CHAT_MODEL`.

> The OpenAI code paths are covered by unit tests with a mocked client (tool-calling loop, batching, step limit). The offline path is what the sample output above comes from.

## Job description format

Put hard requirements as bullets under a *Requirements* heading and optional ones under *Nice to have*. See `data/job_description.txt`.

## Privacy and fairness

- Blind screening is on by default (`--no-blind` to turn off). A test checks that swapping a resume's name, email, phone, links and gender produces identical scored text and score.
- Contact details are only exported if you pass `--contact`.
- The tool ranks for **human review**. It does not decide, and shouldn't be the only filter. Redaction removes obvious identity cues, not every proxy (for example a university name or city); audit outcomes for your own use.
- Resumes contain personal data. Check the data-protection rules that apply to you before processing real applicants, and if you use the OpenAI API, review its data terms.

## Limitations

- Skill matching uses a fixed taxonomy; skills outside it are only found through retrieval. Extend `src/recruitrag/skills.py`.
- Years of experience are estimated from date ranges by year, so they are approximate.
- The offline TF-IDF backend matches words, not meaning; it will miss synonyms that embeddings catch. It is also fitted on the batch you screen, so scores shift slightly with the candidate pool (rankings stay stable; compare scores within one run).
- Resume layouts vary; heavily designed or scanned PDFs may extract poorly (no OCR).
- English only.

## Project layout

```
src/recruitrag/
  parsing.py     read PDF / DOCX / TXT
  privacy.py     contact extraction + redaction
  skills.py      taxonomy, implications, years of experience
  jd.py          job description -> requirements
  embeddings.py  TF-IDF and OpenAI backends
  index.py       chunking + vector search
  scoring.py     hybrid explainable scoring
  pipeline.py    screen()
  agent.py       tool-calling recruiter agent (+ offline router)
  report.py      CSV / JSON / Markdown / HTML
  cli.py  api.py            interfaces
app.py                      Streamlit UI
tests/                      pytest suite
```

## Development

```bash
pip install -e ".[all]" reportlab
pytest -q
```

## Roadmap

- Cross-encoder reranking and a labelled evaluation set (precision@k against recruiter decisions)
- OCR for scanned resumes
- Persistent vector store (FAISS / pgvector) for large candidate pools
- Bias audit report (score distributions across redacted attributes)

## License

MIT. Built by Muhammad Bilal Khan.
