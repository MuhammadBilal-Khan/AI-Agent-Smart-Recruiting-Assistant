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

### Next.js workspace

With the API running locally, install Node.js and pnpm, configure WorkOS AuthKit, then run:

```powershell
.\scripts\install_web.ps1
Copy-Item web\.env.local.example web\.env.local
Set-Location web
pnpm dev
```

Set `WORKOS_CLIENT_ID`, a random `WORKOS_COOKIE_PASSWORD` of at least 32 characters, and the callback URI `NEXT_PUBLIC_WORKOS_REDIRECT_URI=http://localhost:3000/auth/callback` in `web/.env.local`. Generate a cookie password with `node -e "console.log(require('crypto').randomBytes(32).toString('base64url'))"`. Register that exact callback URI in WorkOS. Set the same WorkOS client ID in the API's `OIDC_CLIENT_ID`, and configure `OIDC_ISSUER_URL` and `OIDC_JWKS_URL` from that client's OpenID discovery document. WorkOS access tokens may omit `aud`; in that case leave `OIDC_AUDIENCE` empty and rely on the validated `client_id` claim. Configure the WorkOS access-token template to include `email` and `email_verified`; verified email is required for workspace creation and invitation acceptance. `WORKOS_API_KEY` is optional for sign-in. Set `RECRUITING_API_URL` if the API is not at `http://127.0.0.1:8000`.

Open `http://localhost:3000`. Users can create a workspace (becoming its first administrator), accept a verified-email invitation, select among memberships, and manage members/invitations in Settings. Invitation delivery is not configured; an administrator must share the generated single-use link securely. Access tokens remain server-side in the Next.js-to-FastAPI proxy; the selected tenant is stored in an HttpOnly cookie and FastAPI rechecks membership on every tenant-scoped request. See the [project inventory](docs/project-inventory.md) and [delivery phases](docs/delivery-phases.md) for the verified state and remaining release gates.

## Organization deployment

Follow [docs/go-live.md](docs/go-live.md) to put RecruitRAG on a server with your own domain. In short:

```bash
sh scripts/setup_server.sh app.yourcompany.com   # creates .env and .db-secrets.env with fresh secrets
# fill in the WorkOS and email settings in .env, then:
docker compose --env-file .env --env-file .db-secrets.env up --build --detach --wait
docker compose --env-file .env --env-file .db-secrets.env exec api python -m recruitrag.preflight
```

The stack contains an HTTPS entrance (Caddy), the workspace, API, worker, retention, encrypted backups, and PostgreSQL. Only the entrance is public. The database has no route to the internet, and the app uses a restricted database user under row-level security.

To try the whole production setup without any accounts, run `bash rehearsal/run.sh`. It uses stand-ins for WorkOS and the mail server, signs up a stranger who hires someone, then destroys the database and restores it from a backup.

`DATA_ENCRYPTION_KEY` protects every saved record. Losing it, or changing it without re-encrypting, makes them unreadable. The database users are created only when the data volume is first created; for an existing volume, back it up and add equivalent users and grants before upgrading.

The original Streamlit prototype is still available with `--profile legacy`. It is single-organization and needs `.streamlit/secrets.toml`, copied from the example.

### Configuration

| Variable | Purpose |
|---|---|
| `RECRUITRAG_ENV` | `development` for local work; any other value requires OIDC and PostgreSQL. |
| `RECRUITRAG_AUTH_MODE` | `disabled` only for local development; `oidc` for organization deployments. |
| `DATABASE_URL` | Runtime application SQLAlchemy URL; use a non-owner PostgreSQL role in production. |
| `MIGRATION_DATABASE_URL` | Privileged schema-migration URL; keep it out of the API runtime. |
| `RETENTION_DATABASE_URL` | Restricted worker URL; can execute only the expired-run cleanup function. |
| `PROVISIONING_DATABASE_URL` | Operator-only URL for the tenant and membership commands. |
| `ORGANIZATION_ID` | Local-development tenant ID and legacy Streamlit scope. |
| `OIDC_ISSUER_URL`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL`, `OIDC_CLIENT_ID` | OIDC token issuer, optional audience, JWKS endpoint, and expected WorkOS client ID. |
| `WORKOS_CLIENT_ID`, `WORKOS_COOKIE_PASSWORD` | AuthKit client identifier and key for encrypting the server-side session cookie. |
| `NEXT_PUBLIC_WORKOS_REDIRECT_URI` | Registered WorkOS callback URL; must point to `/auth/callback`. |
| `WORKOS_API_KEY` | Optional AuthKit server key; not needed for sign-in, sign-up, or session handling. |
| `RECRUITING_API_URL` | FastAPI origin used by the server-side Next.js proxy. |
| `OIDC_ALLOWED_EMAIL_DOMAINS` / `OIDC_REQUIRED_GROUPS` | Optional global sign-in allowlists; tenant membership remains the API authorization boundary. |
| `OIDC_ROLE_CLAIM`, `OIDC_GROUP_CLAIM` | Claim names used by optional OIDC role/group checks in the legacy Streamlit UI and API login restrictions. |
| `DATA_ENCRYPTION_KEY` | Fernet key for all persisted screening payloads, including redacted text and identity records. Required outside development. |
| `RETENTION_DAYS` | Screening-run retention window, from 1 to 3650 days (default 90). |
| `ALLOW_EXTERNAL_AI` | `true` permits recruiters to opt into configured external model processing; default `false`. |
| `OPENAI_API_KEY` | Optional model credential; by itself it does not enable external processing. |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | Stripe API credential and webhook signing secret; use test-mode values until billing acceptance checks pass. |
| `STRIPE_PRICE_<PLAN>` | Stripe recurring price ID for a plan. Configure one environment variable per plan (for example `STRIPE_PRICE_STARTER=price_...`); RecruitRAG does not define or assume pricing. |
| `RECRUITRAG_DOMAIN` | Compose only: the public domain. Sets the web address, sign-in callback, and HTTPS certificate together. |
| `RECRUITRAG_WEB_URL` | Public address used in every link sent to candidates, for sign-in, and for Stripe. Must be HTTPS outside development. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USERNAME`, `SMTP_PASSWORD` | Outgoing email, always over STARTTLS. |
| `ALERT_EMAIL`, `ALERT_WEBHOOK_URL` | Who is told when something breaks. |
| `BACKUP_PUBLIC_KEY`, `BACKUP_INTERVAL_HOURS`, `BACKUP_KEEP_DAYS`, `BACKUP_REMOTE`, `BACKUP_S3_*` | Encrypted backups and their off-site copy. |

Stripe billing uses subscription Checkout Sessions and the Stripe customer portal. Configure a webhook endpoint at `/billing/stripe/webhook` for checkout completion, subscription lifecycle, and invoice events. Subscription and invoice state is updated only from verified, idempotently processed Stripe webhooks; a redirect from checkout does not activate a subscription.

Streamlit OIDC client settings go in the ignored `.streamlit/secrets.toml` file; use the example as a template. Do not put credentials in the repository or container image.

## Screening workflow

1. Add a job description and up to 50 resumes (PDF, DOCX, TXT, or Markdown; 10 MB per file and 50 MB total).
2. Review anonymous IDs, requirement evidence, and gaps. Experience is an estimate and should be verified.
3. Reveal identity only when necessary. In production, identity data is encrypted at rest and each reveal is audited.
4. Use a human-led review and document the independent decision. Export a CSV or HTML evidence report when needed.

Production saved runs contain the job description, redacted resume text, criteria, evidence, scores, and identity details in one encrypted payload. Original resume files are not retained. Identity details are revealed only on request; the key is not stored in PostgreSQL. Local development may persist unencrypted synthetic data. Expired runs are removed by the retention worker.

### API overview

### Background jobs and integration exchange

Run a worker with a configured `DATABASE_URL`. It finds every active organization that has work due, so new customers need no setup. Pass `--tenant-id` or set `WORKER_TENANT_IDS` only to dedicate a worker to particular organizations.

```powershell
python -m recruitrag.worker
```

The Compose worker starts with the other services. Applications are not scored and email is not sent without it.

```powershell
docker compose --env-file .env --env-file .db-secrets.env up --build
```

The worker scores applications, sends email, writes interview reminders, and processes scheduled task reminders. It retries failures up to five attempts, and exposes job status through `GET /jobs`. An administrator can requeue a failed job with `POST /jobs/{job_id}/retry`.

Email needs `SMTP_HOST` and `SMTP_FROM`, and optionally `SMTP_PORT` (587), `SMTP_USERNAME` and `SMTP_PASSWORD`; the connection always uses STARTTLS. Without them, messages are saved on the candidate and not sent. Set `RECRUITRAG_WEB_URL` to the public address of the web app, because it is used in booking, scorecard, and offer links.

### Try the full hiring flow

```bash
python scripts/seed_demo.py demo.db
```

This creates a fictional company with applicants at every stage. Start the API and worker with `DATABASE_URL=sqlite:///./demo.db`, and the web app with `RECRUITRAG_LOCAL_DEMO=true`, which skips sign-in in development on this computer only.

`POST /integrations/applications` imports an application using a provider and external ID. Repeating the same reference returns the existing application. `GET /integrations/applications/export?updated_since=...` returns paginated application changes. These endpoints provide an exchange interface for a connector. Live vendor synchronization remains to be configured and implemented.

`GET /usage?month=YYYY-MM` reports retained record counts for planning. It is not an invoice or payment ledger.

- `GET /health` — database connectivity check.
- `GET /ready` — deployment readiness check; route traffic only after this succeeds.
- `GET /status` — for uptime monitors; answers 503 and names the failing part when work is late, a backup is missing, or the database is down.
- `GET /organizations`, `POST /organizations` — list memberships and create a workspace for the verified identity (creator becomes administrator).
- `GET /organization/members`, `PATCH /organization/members/{membership_id}` — administrator member management; the last active administrator cannot be removed or demoted.
- `GET /organization/invitations`, `POST /organization/invitations`, `DELETE /organization/invitations/{invitation_id}` — create, inspect, and revoke seven-day, single-use, verified-email invitations.
- `POST /organizations/invitations/accept` — accept an invitation whose email matches the authenticated identity's verified email.
- `POST /workflows` — publish a new version of a recruiting pipeline using a key and an ordered list of `{key, label}` stages. Administrator access is required.
- `GET /workflows` — list published pipeline versions. Set `workflow_id` when creating a requisition to use that version. Applications start at its first stage and can move only to its listed stages. Requisitions without a workflow use `new`, `screen`, `interview`, and `offer`.
- `POST /requisitions`, `GET /requisitions`, `GET /requisitions/{requisition_id}` — create a draft requisition and view tenant-scoped requisitions.
- `POST /requisitions/{requisition_id}/submit`, `GET /requisitions/{requisition_id}/approvals`, `POST /requisitions/{requisition_id}/approvals/{approval_id}/decision` — submit a draft, review its approval record, and record an independent administrator's decision.
- `POST /requisitions/{requisition_id}/applications`, `GET /requisitions/{requisition_id}/applications` — add candidates to approved requisitions and list applications without exposing identity.
- `GET /applications/{application_id}/identity` — reveal encrypted candidate name, email, and phone to a recruiter; every reveal is audited.
- `POST /public/{tenant_id}/jobs/{public_slug}/applications` — public application form, limited per hour to 10 attempts per applicant address and 300 per organization. Beyond that it returns `429` with `Retry-After`. Change the limits with `PUBLIC_APPLICATIONS_PER_CLIENT_HOUR` and `PUBLIC_APPLICATIONS_PER_ORGANIZATION_HOUR`. Addresses are stored only as keyed hashes. In production, put a load balancer that sets `X-Forwarded-For` in front of the web server and list the web server and load balancer in `TRUSTED_PROXY_CIDRS`; otherwise applicants can forge their address or share one limit. The limit runs after the upload is received, so also cap request size and connection rate at the load balancer.
- `GET /candidates/{candidate_id}/export` — administrator-only export of the identity, applications, document text, interviews and feedback, messages, offers, tasks, external references and matching saved screening results. Runs that match by name only are listed under `possible_screening_runs`. Original files are downloaded separately from `/documents/{document_id}/download`.
- `DELETE /candidates/{candidate_id}` — administrator-only permanent erasure of the same records, including the matching resume inside saved screening runs. A de-identified application row and any external reference remain, so counts stay correct and a connector cannot re-import the person. Audit events are append-only, so free-text stage-change reasons and backups are not erased. Saved runs are matched by email, or by phone and name. If other runs match by name only, the request returns 409 until you choose with `?name_matches=erase` or `keep`; `GET /candidates/{candidate_id}/screening-matches` gives the counts first. A resume whose name, email and phone could not be read cannot be matched and stays until its retention period ends. If any unexpired run cannot be decrypted, the request returns 503, names the run, and deletes nothing.
- `POST /applications/{application_id}/stage` — record a recruiter-owned stage/status decision and reason; closed applications cannot be changed.
- Interview routes support scheduling and listing under `/applications/{application_id}/interviews`, cancellation at `/interviews/{interview_id}/cancel`, and recording or retrieving scorecard feedback at `/interviews/{interview_id}/feedback`. Scheduling takes timezone aware `starts_at` and `ends_at`, an `interviewer` and a list of `criteria`. Feedback takes `ratings` from 1 to 5 for each criterion and `notes`.
- `POST /documents/preview` — upload PDF, DOCX, TXT or Markdown files as multipart `documents` and optionally supply a `query` to find matching passages. This preview is temporary and does not save documents.
- `POST /candidates/{candidate_id}/documents` — retain a file from multipart `document` and its extracted text. Each upload creates a history entry.
- `GET /candidates/{candidate_id}/documents` — list history with `limit` and `offset`.
- `GET /candidates/{candidate_id}/documents/search?q=Python` — search saved text for a case insensitive phrase.
- `GET /documents/{document_id}/download` — download the original file.

`GET /documents/by-skill?skill=Python` searches the indexed canonical skill mentions across documents, with `limit` and `offset`. Skill names are stored separately for indexing. New uploads populate the index automatically. After migration `0007`, run `uv run python scripts/backfill_document_skills.py --tenant-id <tenant-id>` for each organization with existing documents and a configured `DATABASE_URL`.

Candidate phrase search uses the skill index for queries matching a canonical skill name. Documents without the current literal index remain included through a scan until backfilled. Other phrases still scan candidate documents. Run the backfill again to populate the literal index for older records. The PostgreSQL migrations and deployment configuration require review before production use. The functional tests use SQLite and synthetic data.
- `POST /screen` — start an on-demand screening run; blind screening is mandatory outside development.
- `GET /runs` and `GET /runs/{run_id}` — list and retrieve organization runs.
- `GET /runs/{run_id}/identities` — explicitly reveal encrypted identity records; recruiter access is required and access is audited.
- `POST /chat` — ask the recruiter assistant about a saved run.
- `GET /admin/audit` — inspect audit events; administrator role is required.

In development, API authentication is disabled for local testing only. In production, API endpoints require OIDC bearer tokens with the configured issuer and either the configured audience or the expected client ID. Optional domain/group allowlists can further restrict sign-in; API permissions come from active tenant membership. Do not expose the development profile to a network.

Tenant-scoped API routes also require `X-Tenant-ID`. The API checks that the verified OIDC issuer and subject have an active membership in that tenant; the header alone grants no access. Authenticated users with a verified email can create a workspace in the Next.js app; the trusted operator container remains available for initial setup and recovery after applying migrations:

```powershell
docker compose --env-file .db-secrets.env run --rm admin tenant-create --slug example-org --name "Example Organization"
docker compose --env-file .db-secrets.env run --rm admin membership-grant --tenant-id <tenant-id> --issuer https://id.example.com/ --subject <oidc-subject> --role admin
```

PostgreSQL row-level security uses transaction-local `app.current_tenant` context set by the tenant-scoped data store. The Next.js tenant-aware entry and member-management UI is implemented. Before customer production, configure and verify the live WorkOS flow, add tenant-scoped object storage, and extend isolation coverage to every API, background worker, export, and UI path.

### Verify PostgreSQL tenant isolation

The SQLite suite does not exercise PostgreSQL row-level security. To run the check in Docker Desktop, copy `.db-secrets.env.example` to `.db-secrets.env`, set four unique URL-safe passwords, and run:

```powershell
./scripts/run_postgres_rls.ps1
```

The runner starts an isolated PostgreSQL 17 test container on port 55432 with temporary storage, applies migrations, and checks role privileges, tenant-scoped reads, empty reads without tenant context, rejection of a forged cross-tenant write, self-service organization creation, and email-bound single-use invitation acceptance. It removes the test container when finished. Do not use production credentials or a production database. For an existing disposable PostgreSQL server, set `RLS_TEST_MIGRATION_DATABASE_URL`, `RLS_TEST_APP_DATABASE_URL`, and `RLS_TEST_PROVISIONING_DATABASE_URL` locally and run `uv run --extra postgres python scripts/check_postgres_rls.py`; all three URLs must target the same server and a database whose name ends in `_test`.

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
- Organization sign-in, onboarding, selection, invitations, and membership administration are implemented in the Next.js workspace, but a real WorkOS tenant setup and PostgreSQL tenant-isolation run are still required. The recruiting UI and hiring journey remain incomplete. Enterprise ATS synchronization, durable production workflows, and formal compliance evidence remain future work.

## Development and tests

```powershell
python -m pip install -e ".[all]" reportlab
python -m pytest -q
```

The synthetic resumes in `data/resumes` are test/demo fixtures. Replace them only with data you are authorized to process.

## License

MIT. Built by Muhammad Bilal Khan.
