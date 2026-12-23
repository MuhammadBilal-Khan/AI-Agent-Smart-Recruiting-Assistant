# Delivery phases

Deliver one phase at a time. A phase is complete only when all its stated outcomes and verification criteria are met; partial foundations do not count as completion. See the [project inventory](project-inventory.md) for the evidence snapshot and current gaps.

| Phase | Deliverable | Current status |
|---|---|---|
| 1 | Current project inventory and architecture | **Complete.** Existing features, architecture, verification limits, and gaps are documented in the project inventory. |
| 2 | Organization onboarding and identity | **Implementation complete; verification pending.** WorkOS AuthKit entry, verified-email workspace creation, tenant selection, server-side API proxy, invitations, and member administration are implemented. A real WorkOS login/callback and verified-email invitation journey still need configured credentials. |
| 3 | Jobs, candidate CRM, and careers portal | **Complete.** Approved requisitions can be published; public listings and applications work; candidate identity and resume data are protected; duplicates return the original application; recruiters can review candidate profiles and application history. Browser checks verified first-time and duplicate submissions. |
| 4 | Configurable pipelines | **Complete.** Organizations publish versioned workflows with ordered stages, terminal outcomes, and explicit allowed transitions. Requisition assignment and application stage changes enforce the selected workflow and outcome rules. |
| 5 | AI document processing | **Complete.** PDF/DOCX/text parsing feeds source-linked structured skills, experience, education, evidence, quality warnings, and an identity-excluded fairness view. Recruiters can correct and audit extraction reviews; blind screening has focused identity-swap verification. |
| 6 | Workflow automation | **Complete.** Organization rules trigger stage-change task automation, jobs use payloads and deduplication, worker leases and retries persist error state, manual retry is available, and task execution is idempotent. |
| 7 | Interviews, communications, and offers | **Implementation complete; live delivery verification pending.** Interview scheduling, rescheduling, cancellation, overlap checks, calendar downloads, scorecards, tasks, encrypted communication drafts, offer drafts, approval outcomes, and onboarding handoff tasks are implemented. Live external calendar delivery, email/in-app delivery, and signed-in end-to-end verification remain. |
| 8 | ATS and calendar integrations | **Partial foundations.** Application import/export and calendar file download exist. Live provider sync, reconciliation, and connector lifecycle remain. |
| 9 | Billing and customer administration | **Not started.** Usage counts are not billing; subscriptions, invoices, plans, and customer lifecycle remain. |
| 10 | Reporting and operations | **Partial foundations.** Health, audit, job status, usage counts, and feedback exist. Production telemetry, analytics, support operations, and recovery exercises remain. |
| 11 | Pilot and independent review | **Not started.** Pilot feedback tooling and a trial guide exist, but no completed customer pilot or independent production review is evidenced. |
| 12 | Commercial launch | **Not started.** Requires all preceding release gates, paid onboarding, and operational support. |

## Current verification baseline

The current Python suite passes **55 tests with 1 skipped**; Alembic reports one head, `20261222_0016`. The complete migration chain passes on temporary SQLite, including upgrade/downgrade/upgrade round trips, and the disposable PostgreSQL 17 migration/RLS check passes, including organization creation and invitation acceptance. Frontend typecheck and production build pass with Node.js 24.24.0/pnpm 11.25.0. Browser checks verified the public careers listing, job details, first-time application confirmation, and case-insensitive duplicate confirmation. Applicant/profile/document lifecycle, structured extraction review, custom workflow transition enforcement, and idempotent stage automation are covered by focused API tests. Unauthenticated workspace API requests return 401 and cross-origin organization selection returns 403. Real WorkOS sign-in, verified-email claims, and the signed-in journey remain unverified because no WorkOS credentials are configured. Dependency installation required pnpm's `--trust-lockfile` option because supply-chain metadata verification was unavailable; see the inventory for this limitation and other launch gates.

**Next:** Phase 7, interviews, communications, and offers. Live identity verification, external communications, and production-scale AI quality/fairness review remain verification gates before production use.
