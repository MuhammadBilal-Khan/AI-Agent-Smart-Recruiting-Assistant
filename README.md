# RecruitRAG

**An evidence-first recruiting workspace for human review.**

RecruitRAG compares a job description with a batch of resumes, shows the passages behind each requirement match, and helps recruiters inspect evidence. It is not an applicant-tracking system and must not make hiring, rejection, or eligibility decisions.

## What changed

- **Anonymous screening:** each blind-screening run assigns random candidate IDs; filenames and common identity cues do not appear in ranking output.
- **Evidence-led review:** inspect requirement matches, resume excerpts, missing evidence, and approximate experience instead of relying on an opaque score.
- **Organization controls:** PostgreSQL persistence, OIDC authentication, recruiter/admin roles, access audit events, configurable retention, and a periodic deletion worker.
- **Privacy by default:** external AI is disabled unless an administrator opts in. Production persists the complete screening payload encrypted; identity details are revealed only on request, with an audit event.
- **Safer ingestion:** PDF, DOCX, TXT, and Markdown uploads are bounded by file count and size; malformed and oversized documents are rejected with an actionable message.
- **Recruiter workspace:** role setup, candidate review, evidence details, export, saved runs, and governance guidance.

## Local development

Requires Python 3.10 or later.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[all]"
streamlit run app.py
```

The local development mode uses SQLite and synthetic sample resumes. Development records are not encrypted unless `DATA_ENCRYPTION_KEY` is configured, so do not process real applicant data without organization controls. The app opens at `http://localhost:8501`.

Run the API separately:

```powershell
uvicorn recruitrag.api:app --reload
```

The API is available at `http://localhost:8000`; health is at `/health` and interactive API docs are at `/docs`.

## Organization deployment

The included Compose setup runs PostgreSQL, the API, the web workspace, and an hourly data-retention worker. It binds web/API ports to localhost; put a TLS reverse proxy and network controls in front of it before providing remote access.

1. Copy `.env.example` to `.env`.
2. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`.
3. Configure an OIDC client in your identity provider. Set `OIDC_ISSUER_URL`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL`, and either `OIDC_ALLOWED_EMAIL_DOMAINS` or `OIDC_REQUIRED_GROUPS`. Include the configured role claim (`recruiter` and/or `admin`) in the ID token and API access token.
4. Set a strong `POSTGRES_PASSWORD`. Generate an application data-encryption key with:

   ```powershell
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

   Store that output in `DATA_ENCRYPTION_KEY` in your secret manager or protected `.env` file. Back it up securely: losing or rotating the key without re-encrypting data makes saved screening records unreadable.

5. Set `RECRUITRAG_ENV=production` and `RECRUITRAG_AUTH_MODE=oidc`, then start the services:

   ```powershell
   docker compose up --build
   ```

The API runs Alembic migrations before serving. Production startup fails closed if PostgreSQL, OIDC organization restrictions, or the data-encryption key are not configured. Keep `.env` and `.streamlit/secrets.toml` out of source control. Configure PostgreSQL disk encryption, backups, TLS termination, secrets rotation, and monitoring in your hosting environment.

### Configuration

| Variable | Purpose |
|---|---|
| `RECRUITRAG_ENV` | `development` for local work; any other value requires OIDC and PostgreSQL. |
| `RECRUITRAG_AUTH_MODE` | `disabled` only for local development; `oidc` for organization deployments. |
| `DATABASE_URL` | SQLAlchemy URL; PostgreSQL is required outside development. |
| `ORGANIZATION_ID` | Organization namespace for runs and audit events. |
| `OIDC_ISSUER_URL`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL` | Token issuer, audience, and signing-key endpoint. |
| `OIDC_ALLOWED_EMAIL_DOMAINS` / `OIDC_REQUIRED_GROUPS` | Organization boundary; at least one is required outside development. |
| `OIDC_ROLE_CLAIM`, `OIDC_GROUP_CLAIM` | Claim names for app roles and organization groups. |
| `DATA_ENCRYPTION_KEY` | Fernet key for all persisted screening payloads, including redacted text and identity records. Required outside development. |
| `RETENTION_DAYS` | Screening-run retention window, from 1 to 3650 days (default 90). |
| `ALLOW_EXTERNAL_AI` | `true` permits recruiters to opt into configured external model processing; default `false`. |
| `OPENAI_API_KEY` | Optional model credential; by itself it does not enable external processing. |

Streamlit OIDC client settings go in the ignored `.streamlit/secrets.toml` file; use the example as a template. Do not put credentials in the repository or container image.

## Screening workflow

1. Add a job description and up to 50 resumes (PDF, DOCX, TXT, or Markdown; 10 MB per file and 50 MB total).
2. Review anonymous IDs, requirement evidence, and gaps. Experience is an estimate and should be verified.
3. Reveal identity only when necessary. In production, identity data is encrypted at rest and each reveal is audited.
4. Use a human-led review and document the independent decision. Export a CSV or HTML evidence report when needed.

Production saved runs contain the job description, redacted resume text, criteria, evidence, scores, and identity details in one encrypted payload. Original resume files are not retained. Identity details are revealed only on request; the key is not stored in PostgreSQL. Local development may persist unencrypted synthetic data. Expired runs are removed by the retention worker.

### API overview

- `GET /health` — database readiness.
- `POST /screen` — start an on-demand screening run; blind screening is mandatory outside development.
- `GET /runs` and `GET /runs/{run_id}` — list and retrieve organization runs.
- `GET /runs/{run_id}/identities` — explicitly reveal encrypted identity records; recruiter access is required and access is audited.
- `POST /chat` — ask the recruiter assistant about a saved run.
- `GET /admin/audit` — inspect audit events; administrator role is required.

In development, API authentication is disabled for local testing only. In production, API endpoints require OIDC bearer tokens with the configured issuer, audience, organization restriction, and app role. Do not expose the development profile to a network.

## Scoring and model behavior

The default offline backend combines taxonomy-based skill coverage with TF-IDF passage retrieval. Scores and thresholds are heuristics, not calibrated probabilities or measures of candidate quality. Retrieval results can vary with the candidate batch.

External AI is opt-in at two levels: an administrator enables `ALLOW_EXTERNAL_AI=true`, and the recruiter turns off “Keep processing offline” for a run. Only redacted resume text is sent to the configured model provider. Review that provider’s contract, retention, and data-processing terms before enabling it.

## Safety and fairness

- Human reviewers remain responsible for every decision. The app does not automatically reject, shortlist, contact, or hire applicants.
- Redaction and anonymous IDs reduce direct identity exposure but do not remove proxies such as schools, locations, career gaps, language, or writing style.
- Validate job criteria for necessity and relevance; evaluate outcomes for disparate impact with an approved, lawful process. Do not infer protected attributes or use them as selection criteria.
- Use a documented retention schedule, access policy, incident process, and applicant notice appropriate to your jurisdiction.
- This project is not a legal compliance certification or a validated employment assessment.

## Known limitations

- There is no live Greenhouse, Lever, Workday, or other ATS connector yet. The initial workflow is recruiter-started batch upload and export; a vendor integration should be scoped around the organization’s permissions, consent, and retention policies.
- No OCR is included for scanned PDFs. English-only parsing and a fixed skills taxonomy can miss qualifications and synonyms.
- Years-of-experience estimates from resume date ranges are approximate; employment breaks and concurrent roles can be misinterpreted.
- There is no benchmark proving predictive validity, fairness, or job-relatedness. Scores must not be used as automatic cutoffs.
- PostgreSQL should be backed up and encrypted by the operator. Run migration and backup/restore drills before launch.
- This baseline is intended for a single organization deployment. Multi-tenant SaaS isolation, enterprise ATS synchronization, background queues, and formal compliance evidence are outside the current implementation.

## Development and tests

```powershell
python -m pip install -e ".[all]" reportlab
python -m pytest -q
```

The synthetic resumes in `data/resumes` are test/demo fixtures. Replace them only with data you are authorized to process.

## License

MIT. Built by Muhammad Bilal Khan.
