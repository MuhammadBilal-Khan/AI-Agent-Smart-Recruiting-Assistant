# RecruitRAG operations runbook

## Health checks

- `/health` verifies database connectivity.
- `/ready` is the deployment readiness endpoint.
- The API returns `X-Request-ID` and logs request method, path, status, and duration.
- The Compose API and workspace containers include Docker health checks.

An orchestrator should route traffic only after `/ready` succeeds. `/health` may remain available for process diagnostics when a database is temporarily unavailable.

## Deployment

1. Back up PostgreSQL and verify the encryption-key backup.
2. Run migrations with the migration owner role.
3. Confirm migration heads and the disposable RLS test suite.
4. Start API, worker, and retention services.
5. Confirm `/ready`, `/health`, signed-in access, and tenant selection.
6. Verify scheduled jobs and external-provider webhooks.
7. Run a post-deployment smoke test using synthetic records only.

## Background jobs

- Inspect `GET /jobs` with an administrator account.
- Requeue a failed job with `POST /jobs/{job_id}/retry`.
- Repeatedly failing jobs require the recorded `last_error` to be reviewed.
- Jobs are tenant-scoped and use deduplicated execution keys.

## Incident response

1. Record incident start time, owner, impact, and customer scope.
2. Stop external writes or disable affected connectors when they may cause duplicate or unsafe actions.
3. Preserve logs and audit events before making destructive changes.
4. Use `/ready`, container status, database health, and recent job failures to isolate the failing component.
5. Restore traffic only after a synthetic end-to-end check succeeds.
6. Document root cause, corrective actions, and follow-up owners.

## Recovery

- Restore PostgreSQL before restarting API workers.
- Restore the same `DATA_ENCRYPTION_KEY` used by the encrypted records.
- Never restore a database volume while application and migration services are writing.
- After restoration, run migrations, RLS checks, `/ready`, and a synthetic tenant workflow.
- If encrypted payload decryption fails, stop writes and escalate key recovery; do not rotate the key without a re-encryption plan.

## Support and escalation

The pilot/support owner must maintain:

- Customer impact and severity definitions.
- A named security/privacy escalation route.
- Provider escalation contacts for WorkOS, Stripe, ATS, calendar, and email services.
- A tenant-safe support process that does not expose identity or applicant details.
- Audit evidence for every production support action.
