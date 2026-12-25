# RecruitRAG project inventory

**Snapshot:** 2026-12-22
**Status:** Phase 1 complete; Phase 2 implementation is complete pending live identity verification; Phase 3 implementation and acceptance checks are complete; Phase 4 configurable pipeline implementation and acceptance checks are complete; Phase 5 AI document processing implementation and acceptance checks are complete; Phase 6 workflow automation implementation and acceptance checks are complete; Phase 7 interview, communication, and offer foundations are complete pending live provider delivery verification; Phase 8 ATS/calendar connector lifecycle and reconciliation foundations are complete pending live provider verification; Phase 9 Stripe billing implementation is complete pending live account verification. This is not a production-readiness or compliance certification.

## Executive summary

RecruitRAG has moved beyond the original resume-screening prototype: it now has a tenant-aware API and data model, requisition approvals and publishing, a public careers and application flow, candidate profiles and document handling, interviews, tasks, offers, background jobs, and a Next.js recruiter workspace. Phase 3's public candidate flow has been browser-verified, and candidate deduplication, profile, history, and document handling are covered by API tests. The full platform and operational controls are not yet production-ready.

The current product still includes the original blind resume-screening and Streamlit experience. The Next.js workspace has WorkOS sign-in/sign-up, verified-email workspace creation and invitations, organization selection, server-side API proxying, administrator member settings, recruiter requisition workflows, candidate profiles, and a public careers experience. The recruiting workspace remains smaller than the full target product. There is no live ATS, calendar, email, billing, or HRIS connector. Real WorkOS sign-in and the full signed-in journey, comprehensive tenant isolation across every route, recovery, AI quality, and launch reviews have not been verified end to end. The current disposable PostgreSQL migration/RLS check passes for its covered paths.

**Recommendation:** retain the existing parsers, evidence retrieval, and recruiting domain foundations, but make the approved human-owned hiring workflow the product's primary journey. Keep screening scores advisory and separate from decisions.

## Current architecture

| Area | Present implementation | Difference from target |
|---|---|---|
| Web | Next.js App Router, React, TypeScript, CSS in `web`; WorkOS AuthKit session, login/callback, organization selection, a server-side FastAPI proxy, member/invitation settings, recruiter workflows, candidate profiles, and public careers/job/application pages are implemented. A separate legacy Streamlit app remains in `app.py`. | Workspace does not yet include the full production screen set; real IdP and tenant-isolation journeys remain to be verified. |
| API | FastAPI in `src/recruitrag/api.py`, with Pydantic request models and tenant-scoped API dependencies. | Recruiting routes and legacy screening routes coexist in a large API module; no versioned public API contract or generated frontend client is evident. |
| Domain and persistence | SQLAlchemy models and `RunStore` in `src/recruitrag/storage.py`; Alembic revisions `0001` through `0015`. SQLite is used locally and in functional tests. Compose configures PostgreSQL 17 for deployment. | `RunStore` combines multiple domains. A production deployment and the full migration/rollback lifecycle have not been verified in this assessment. |
| Tenant and identity | WorkOS AuthKit; verified OIDC issuer and client ID; verified-email self-service tenant creation; one-time email-bound invitations; admin role/status management; membership-validated tenant selection; PostgreSQL RLS and separate DB roles. The creator becomes the first admin. | Department/team/preferences, invitation email delivery, actual WorkOS tenant setup, and the real-user flow still need verification. A disposable PostgreSQL RLS test passes, but isolation coverage remains incomplete for every route, worker, export, and file path. |
| Documents and search | Bounded PDF, DOCX, TXT, and Markdown parsing; source-linked structured extraction; identity-excluded fairness metadata; encrypted payloads; extraction review/correction; phrase and canonical-skill searches. | No S3-compatible object store, OCR, malware scanning, measured extraction quality, or storage lifecycle verification. |
| AI and retrieval | Offline TF-IDF retrieval, skill matching, evidence excerpts, resume screening, structured document extraction, and an optional OpenAI-backed model/embedding path. External AI is configurable and screening scores are documented as heuristic. | No complete provider-neutral structured-output interface for every planned AI task, prompt/model registry, production-size representative evaluation set, or consumption/quality metrics. |
| Workflow and background work | Requisition approval, configurable ordered pipeline stages, stage changes, organization automation rules, durable deduplicated jobs, leases, retries, persisted job errors, manual retry, and idempotent task execution. | No Temporal engine, broad trigger/condition configuration, pause/cancel scheduling semantics, approval inbox, or end-to-end proof of external-action idempotency. |
| Integrations | Calendar-event file generation and application import/export endpoints with external-reference deduplication. | No live calendar synchronization, ATS connector, email delivery, job-board publication, or HRIS/onboarding connector. |
| Deployment | Docker images and Compose services for PostgreSQL, migrations, API, retention, optional worker, admin CLI, legacy Streamlit web, and optional Next.js workspace. | Current Compose is a self-hosted reference setup, not the managed hosting/deployment architecture in the product blueprint. No infrastructure-as-code, managed secret integration, or verified production backup/restore run is present. |
| Observability and commercial operations | Health endpoint, audit records, task/job status, monthly retained-record counts, and pilot feedback endpoints/UI. | No demonstrated OpenTelemetry/error-monitoring deployment, billing ledger/Stripe lifecycle, support access workflow, incident/recovery exercises, or operational SLOs. |
| Tests and CI | Pytest functional tests; GitHub Actions tests Python 3.10 and 3.12. | No Playwright end-to-end suite, frontend CI/typecheck job, PostgreSQL migration/RLS job in CI, performance suite, or AI evaluation pipeline is evidenced. |

## Feature inventory against the recruiting journey

| Journey area | Implemented foundation | Material gaps |
|---|---|---|
| Organization management | Verified-identity workspace creation, administrator membership, organization discovery/selection, email-bound invitation acceptance/revocation, member role/status administration, operator provisioning, and PostgreSQL RLS configuration. | Department/team/preferences, email delivery, managed provider setup, real-user flow verification, and complete tenant-isolation coverage. |
| Workforce planning and requisitions | Requisition creation and submission; approval records and independent approval checks. | Headcount/budget planning, configurable approval policies, department/team administration, and complete planning UX. |
| Jobs and publishing | Requisition creation/approval, public job listings and detail pages, and publish/unpublish controls. | Job templates, additional publication channels, and distribution tracking. |
| Applications and candidate records | Public application form and confirmation, required privacy notice consent, encrypted identity and resume storage, organization-level candidate deduplication, candidate profile and application history, document upload/history/download/search, and audited identity reveal. | Talent pools, jurisdiction-specific notice/consent lifecycle, candidate self-service, and a complete retention/data-request workflow. |
| Pipelines | Organization-published versioned workflows, ordered stages, terminal outcomes, explicit allowed transitions, requisition assignment, and enforced application stage changes. | Conditional triggers, role-specific transition approvals, rich visual workflow editing, and workflow change history/recovery remain. |
| Interview operations | Schedule/cancel interviews, criteria, feedback/scorecards, overlap checks, and calendar file download. | Live calendar availability/synchronization, rescheduling, invitations/reminders, time-zone UX validation, and concurrency-safe conflict protection. |
| Communication and offers | Task/reminder records, offer draft/approval/outcome, and onboarding handoff task foundation. | Email templates and delivery, candidate updates, approval inbox, complete offer tracking, and HRIS handoff integration. |
| AI assistance | Screening, document parsing, skill extraction/search, evidence retrieval, and recruiter Q&A/drafting foundations. | Source-linked structured outputs across planned functions, evaluation and fairness evidence, recruiter correction workflow, and production cost/latency/quality observability. |
| Analytics and administration | Tenant-scoped monthly usage, hiring-funnel and operational summaries, CSV exports, audit/job endpoints, retained-record counts, and pilot feedback management. | Production telemetry, support escalation ownership, backup restoration, incident/recovery exercises, and usage-based billing remain. |
| Governance | Audit events for key operations, encrypted saved screening payloads/documents, configurable screening retention worker. | Complete candidate data request/retention lifecycle across all entities and external systems, policy records, legal holds, and verified deletion/recovery. |

## Verification snapshot

Verified in this assessment:

- `uv run pytest -q`: **141 passed, 1 skipped**.
- `uv run alembic heads`: one migration head, **`20261225_0022`**.
- The complete Alembic chain upgrades successfully on temporary SQLite and on disposable PostgreSQL 17.
- `scripts/run_postgres_rls.ps1` passed: application role restrictions, tenant-scoped reads, empty no-context reads, rejected cross-tenant writes, self-service organization creation, and email-bound single-use invitation acceptance.
- Frontend dependencies installed from the frozen lockfile with Node.js **24.24.0** and pnpm **11.25.0**.
- `pnpm run typecheck`: passed.
- `pnpm run build`: passed.
- Production server/browser smoke checks: signed-out workspace and invite screens render; unauthenticated API requests return **401** and cross-origin organization selection returns **403**.
- Public browser journey: careers listing and job details load; first application returns a confirmation; a case-variant repeat submission returns the existing reference with a duplicate-specific confirmation and does not add another application.
- Focused API tests verify candidate deduplication across roles, profile/application history, document persistence, encrypted identity, consent enforcement, and invalid resume rejection.
- Focused workflow tests verify custom stage ordering, allowed transitions, terminal outcomes, and rejection of unconfigured application moves.
- Focused document-processing tests verify source-line evidence, structured extraction, extraction review/correction, and identity-excluded fairness metadata.
- Focused automation tests verify stage-triggered task creation, durable deduplication, worker execution, and idempotency.
- The test output reported a Starlette/httpx deprecation warning.
- Focused organization/OIDC tests cover verified identity onboarding, email-bound single-use invitations, expiry, member role changes, last-admin protection, and WorkOS `client_id` validation.

Not verified in this assessment:

- Real WorkOS login, callback, JWT claim template, verified-email, and invitation flow; no WorkOS credentials are configured in this environment.
- Authenticated Playwright end-to-end tests. Signed-out browser smoke checks and API boundary checks do not prove the complete login/onboarding journey.
- Full production deployment, migration rollback, tenant isolation for every data path, backup restoration, performance, accessibility, AI quality/fairness, and security/compliance review.

The frontend package installation used pnpm's `--trust-lockfile` option after its online supply-chain metadata verification stalled and its offline metadata check failed. The install used `--frozen-lockfile`, so it did not resolve or modify dependency versions; however, this run did **not** independently validate the lockfile against pnpm's `minimumReleaseAge`/`trustPolicy` metadata. Establish and run the project's intended dependency trust policy in CI before production release.

## Production-readiness gaps and release gates

Do not treat the repository as ready for real customer or applicant data until the applicable gates are evidenced:

1. A tenant can onboard, sign in, invite/manage users, and select an organization with configured WorkOS; tenant isolation is tested for every data path.
2. A recruiter and candidate can complete a full requisition-to-application-to-hire journey, including public application intake and human-owned decisions.
3. PostgreSQL migrations and the covered RLS integration checks pass; extend isolation tests to every API, worker, export, and document path; exercise backup restore and retention/deletion.
4. Background workflows survive restart/failure, enforce retries and idempotency, and expose actionable exceptions to recruiters.
5. AI functions have versioned prompts/models, traceable evidence, reviewed evaluation sets, quality/fairness review, and human review controls.
6. External providers are selected and live flows are tested for ATS, calendar, communications, billing, and HRIS as applicable.
7. Observability, incident response, customer support, privacy/compliance assessment, independent security review, and pilot acceptance are documented.

## Next phase

Proceed to **Phase 7: Interviews, communications, and offers**. Live WorkOS login and the signed-in workspace journey remain an external Phase 2 verification gate. External communication delivery, live scheduling, production-size AI quality/fairness evaluation, and every data-path tenant-isolation review remain launch gates; do not treat those controls as complete or use the system with real customer/applicant data until verified.
