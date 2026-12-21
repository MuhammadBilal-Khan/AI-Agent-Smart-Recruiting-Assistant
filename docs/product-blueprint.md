# RecruitRAG product blueprint

## Product direction

Build a configurable, multi-tenant recruiting operations platform with an AI assistant. It should move work forward automatically when the next action is clear, permitted, and reversible. It should ask a person to approve consequential decisions and external commitments.

The best fit is a **workflow-first hybrid**, not one unrestricted general-purpose agent. Deterministic workflow rules handle stages, permissions, deadlines, retries, and audit. Bounded AI tasks handle language-heavy work such as extracting evidence, drafting communications, summarizing interview feedback, and answering questions from authorized records. A conversational agent can invoke those approved tools, but cannot grant itself permissions or skip workflow gates.

This approach is more predictable, testable, and supportable for recruiting operations than making a free-form agent responsible for the entire process. It still allows substantial autonomy for routine coordination. Hiring and selection AI is a regulated, high-impact area in some jurisdictions: the EU AI Act lists recruitment and selection systems among high-risk use cases, and ICO guidance emphasizes meaningful human involvement in recruitment decisions. Build approval, explanation, logging, and tenant policy controls into the product from the start. See the [EU AI Act, Annex III](https://eur-lex.europa.eu/eli/reg/2024/1689/oj/eng), [ICO recruitment guidance](https://ico.org.uk/media/for-organisations/uk-gdpr-guidance-and-resources/employment/recruitment-and-selection-0-0.pdf), and [NIST AI Risk Management Framework](https://www.nist.gov/itl/ai-risk-management-framework). This is a product design baseline, not a claim of legal compliance.

## Default end-to-end workflow

1. **Workforce request and requisition:** capture role, hiring team, budget, location, employment type, approvals, and target dates. Keep approved job criteria versioned.
2. **Job setup and publication:** create an accessible job page and reusable templates; publish only through configured channels and approvals.
3. **Applications and sourcing:** accept applications, import candidates from connected systems, deduplicate records, record source and consent/notice state, and acknowledge receipt.
4. **Initial review:** parse resumes into structured, source-linked facts; identify missing information; let recruiters configure evidence-based review criteria. AI can summarize evidence and draft a review queue, but must not silently reject applicants.
5. **Recruiter and hiring team review:** assign owners, record stage decisions and reasons, keep an immutable event history, and provide candidate status updates under organization policy.
6. **Interviews:** create role-specific interview plans and scorecards, coordinate availability, send approved invitations/reminders, collect independent feedback, and flag missing or late feedback.
7. **Decision and approvals:** summarize evidence and outstanding feedback. An authorized human records the decision, rationale, and any required approvals.
8. **Offer and close:** prepare offers from approved templates, route approvals, track acceptance/decline, and close or reopen the requisition with a reason.
9. **Handoff and retention:** hand off hired-candidate data to configured HR/onboarding systems, manage candidate requests, and apply retention/deletion policy across primary data, files, logs, and vendor integrations.

Organizations can configure stages, fields, permissions, templates, approval rules, SLAs, retention, and integrations. Provide safe defaults and version every workflow/policy change.

## Autonomy and approval model

| Automation level | Examples | Default control |
|---|---|---|
| Automatic, low risk | Parse documents, detect duplicates, assign queues by explicit rules, remind interviewers, sync status, flag stale work | Run automatically; log outcome; make retries safe |
| AI-assisted | Extract job-related evidence with citations, summarize records, draft messages, identify missing feedback | Show sources and uncertainty; recruiter reviews before use |
| Approval required | Publish a job, send first-contact or rejection messages, schedule/change interviews, make an offer, change a candidate's stage based on an AI suggestion | Authorized person approves; record actor, content, and outcome |
| Human decision | Shortlist, reject, select, set compensation, make final hiring decision | Human owns decision; AI must not make or disguise it as a workflow rule |

All consequential actions need explicit permission checks, a preview, idempotency protection, audit records, and a recoverable failure path. Do not infer protected traits or use emotion, facial, voice, or personality inference for candidate evaluation. Treat resumes, job descriptions, and email content as untrusted input; they may contain prompt injection.

## Product roles and tenant model

- **Platform operator:** provisions tenants, manages service health, and handles support through audited, time-limited access.
- **Organization admin:** configures SSO, memberships, roles, workflow, integrations, retention, and policy.
- **Recruiter / TA Ops:** owns requisitions, candidate workflow, communications, and reporting.
- **Hiring manager / interviewer:** accesses assigned requisitions and candidates; submits structured feedback.
- **Viewer / auditor:** read-only access scoped to permitted records and reports.
- **Candidate:** uses a separate public application/status experience and can manage their own permitted information and requests.

Use pooled multi-tenancy initially, with an explicit path to dedicated databases or deployments for enterprise tiers. Resolve tenant from the authenticated membership on every request, never from a client-supplied tenant ID alone. Put `tenant_id` on every tenant-owned record and object; enforce tenant scope in service authorization and PostgreSQL row-level security. Test cross-tenant access for APIs, exports, files, search, background jobs, logs, and support tools. Authentication and tenant isolation are separate controls; see [AWS SaaS tenant isolation guidance](https://docs.aws.amazon.com/whitepapers/latest/saas-architecture-fundamentals/tenant-isolation.html).

## Core data and integration model

Core entities: `Tenant`, `User`, `Membership`, `Role`, `WorkflowDefinition`, `WorkflowVersion`, `Requisition`, `Approval`, `JobPosting`, `Candidate`, `Application`, `ConsentRecord`, `Document`, `Stage`, `Task`, `InterviewPlan`, `Interview`, `Scorecard`, `Feedback`, `Decision`, `Offer`, `Communication`, `IntegrationConnection`, `AuditEvent`, and `RetentionPolicy`.

Keep candidate identity and resume files access-controlled. Store normalized structured facts with a source document and page/snippet provenance. Represent every stage transition and consequential action as an append-only event; current state is derived and can be corrected through a new event. Use a versioned connector boundary for ATS, email/calendar, job boards, identity providers, and HRIS/onboarding. Each connector needs scoped credentials, tenant ownership, retries, idempotency, sync cursors, reconciliation, and disconnect/deletion behavior.

## Final technology choices

| Layer | Choice | Reason / boundary |
|---|---|---|
| Recruiter and candidate web apps | Next.js + TypeScript | Accessible multi-page workflow UI with typed API contracts |
| API and domain services | Python + FastAPI, modular monolith | Reuse Python AI/document ecosystem while keeping business modules explicit |
| Durable system of record | Cloud SQL for PostgreSQL | Relational recruiting workflows, constraints, tenant policies, migrations |
| Resume/file storage | Private Google Cloud Storage | Separate object lifecycle, encryption, and access policy |
| Async work | Cloud Tasks and Cloud Run workers | Durable retries and scalable document/integration tasks; no Redis at launch |
| Runtime | Cloud Run services | Managed containers for web, API, and workers; avoid Kubernetes operations |
| Identity | WorkOS AuthKit; app-owned membership/authorization | Hosted auth and enterprise SSO/SCIM path without outsourcing tenant policy |
| Email | Postmark | Transactional delivery; keep provider replaceable and review data terms |
| Billing | Stripe | Subscription and invoicing integration |
| AI | Provider adapter; begin with one approved model endpoint | Swap providers by policy; minimize data sent; no fine-tuning on applicant data by default |
| Search | PostgreSQL full-text search initially | Add embeddings/pgvector only for a measured retrieval need |
| Observability | OpenTelemetry, Sentry, Cloud Logging/Monitoring | Trace workflow and connector failures without putting resume contents in logs |
| Infrastructure and CI | Terraform, GitHub Actions, Artifact Registry, dependency/image scanning | Reproducible environment and gated deployment |

Choose a hosting region based on customer and data-location requirements. Start with separate development, staging, and production projects. Production should have managed backups/PITR, tested restore procedures, private database connectivity, TLS, secrets management, resource limits, budget alerts, and an availability target appropriate to the service. Cloud SQL provides managed backups and point-in-time recovery; see [Cloud SQL backup guidance](https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/backups).

## Security, privacy, and operational requirements

- Encrypt traffic and stored data; keep application secrets in Secret Manager. Plan key rotation and tested recovery.
- Use least privilege, secure sessions, MFA/SSO controls, rate limits, CSRF/XSS protections, upload validation, malware scanning, and dependency/container scanning.
- Keep PII out of application logs, analytics, error reports, and model prompts where possible. Set explicit access, retention, export, deletion, and legal-hold policies.
- Track every view of sensitive records, identity reveal, export, stage/decision change, AI request, message send, integration sync, admin action, and deletion.
- Document subprocessors, data flows, incident response, backups, disaster recovery, support access, and customer data export/deletion procedures.
- Maintain an AI inventory, task-level evaluation sets, prompt/model versions, evidence traceability, override tracking, drift checks, and bias/error review with appropriate customer governance.
- Provide accessible candidate and recruiter experiences, localization-ready dates/time zones, keyboard navigation, plain-language notices, and reasonable accommodation paths.

## Delivery plan and release gates

1. **Foundation:** repository cleanup, domain model, tenant identity and RLS, migrations, secure sessions, audit/event model, CI and infrastructure. Gate: automated cross-tenant isolation tests pass.
2. **Recruiting core:** requisition approvals, configurable pipeline, candidate/application records, document intake, search, tasks, and human-owned stage decisions. Gate: a complete role can be managed end to end without spreadsheets.
3. **Interview operations:** interview plans, scheduling, scorecards, feedback reminders, and decision records. Gate: permissions, accessibility, and audit coverage reviewed.
4. **Controlled automation:** workflow rules, task queue, communication drafts, approval inbox, retries, and reconciliation. Gate: failure, duplicate, cancellation, and rollback scenarios verified.
5. **AI assistance:** source-linked extraction/summaries and policy-bounded assistant tools, with offline evaluation and prompt-injection testing. Gate: no AI-only rejection/selection; uncertainty and evidence visible.
6. **Commercial readiness:** tenant admin, SSO/SCIM, billing, customer export/deletion, security review, observability, incident drills, backup restore, and pilot feedback. Gate: customer-specific deployment and data terms approved before production use.

## Existing repository disposition

Keep the current resume parsers, evidence retrieval, API concepts, and synthetic fixtures as prototypes. Replace the run-centered persistence and Streamlit product shell as the new domain/workflow model lands. Rework scoring as transparent evidence support; do not promote the current heuristic score or tiers to hiring decisions. Preserve tests that express useful parsing, privacy, and evidence behavior, then add tenant-isolation and workflow tests before using real applicant data.
