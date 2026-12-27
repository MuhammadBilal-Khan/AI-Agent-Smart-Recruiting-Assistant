# RecruitRAG operations runbook

## Health checks

- `/health` verifies database connectivity.
- `/ready` is the deployment readiness endpoint.
- `/status` is public and meant for an uptime monitor. It answers 503 and names `database`, `worker` (work more than 15 minutes late) or `backup` (none in the last interval plus two hours).
- The API returns `X-Request-ID` and logs request method, route, status, and duration. Routes are logged without private link tokens.
- `ALERT_EMAIL` and `ALERT_WEBHOOK_URL` receive unexpected errors, jobs that gave up, and the problems above, at most once an hour each. Alerts carry the error type and code line, never applicant data.
- An alert cannot be sent from a server that is off. Only an outside uptime monitor catches that.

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

Restoring from a backup, for example after losing the server:

1. Set up the server as in [go-live.md](go-live.md), but put your saved `.env` and `.db-secrets.env` back instead of generating new ones.
2. Start only the empty database: `docker compose --env-file .env --env-file .db-secrets.env up -d --wait db`
3. Copy the backup private key to the server, then restore. The file is fetched from off-site storage if it is not on this server.
   `docker compose --env-file .env --env-file .db-secrets.env run --rm -v ./backup-private-key.txt:/key:ro restore <file name> /key`
4. Start everything with `up -d --wait`, run the settings check, and delete the private key from the server.
5. Erase again anyone who was erased after the backup was taken. A restore brings them back.

- Restore PostgreSQL before restarting API workers.
- The restore command refuses a database that already holds data, so it cannot overwrite a live one.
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
