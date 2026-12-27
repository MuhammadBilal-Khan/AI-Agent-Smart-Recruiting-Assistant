# RecruitRAG launch checklist

This checklist is an operational gate, not a production-readiness certification.

## Infrastructure

- [ ] `bash rehearsal/run.sh` passes on the release being deployed.
- [ ] `python -m recruitrag.preflight --test-email` reports nothing to fix on the live server.
- [ ] An outside uptime monitor watches `https://<domain>/status`.

- [ ] Managed PostgreSQL, private network, TLS, and secret-manager integration verified.
- [ ] Migration, application, retention, and provisioning roles least-privileged.
- [ ] Database backup schedule, retention, encryption, and restore drill completed.
- [ ] Encryption-key backup and documented recovery process completed.
- [ ] API, worker, retention, and workspace health/ready checks monitored.
- [ ] Alerts exist for database errors, worker failures, retry growth, webhook failures, and delayed retention.

## Security and privacy

- [ ] Independent security review completed.
- [ ] Dependency and container vulnerability review completed.
- [ ] Tenant-isolation tests pass for every API, worker, export, document, and webhook path.
- [ ] Applicant consent, notice, retention, export, correction, and deletion workflows approved.
- [ ] Candidate export and deletion behavior exercise passed; backup, retention, and vendor deletion propagation are reconciled.
- [ ] Load balancer sets `X-Forwarded-For` and caps request size, `TRUSTED_PROXY_CIDRS` lists every proxy, and a `429` is confirmed separately from two client networks.
- [ ] Production audit review and support-access policy approved.
- [ ] AI quality, fairness, uncertainty, and human-review controls evaluated.

## Identity and integrations

- [ ] WorkOS issuer, callback, verified-email claims, and invitation delivery verified.
- [ ] Stripe test and live webhook delivery, subscriptions, invoices, and portal lifecycle verified.
- [ ] ATS import/export reconciliation verified with real provider credentials.
- [ ] Calendar availability and event delivery verified.
- [ ] Email/in-app communication delivery and opt-out behavior verified.
- [ ] Failure, duplicate, cancellation, and retry behavior verified for each external provider.

## Pilot

- [ ] Named pilot owner, recruiter, hiring manager, support, security, and privacy contacts assigned.
- [ ] Synthetic pilot completed end to end.
- [ ] Feedback review cadence and blocker process established.
- [ ] Pilot acceptance criteria and stop conditions approved.
- [ ] Real-pilot data handling terms approved before applicant data is collected.

## Commercial launch

- [ ] Paid onboarding and customer success workflow approved.
- [ ] Support and incident escalation contacts published.
- [ ] Support runbook and recovery exercise completed.
- [ ] Launch rollback plan and data-retention contacts documented.
- [ ] Final independent sign-off obtained.
