#!/bin/bash
# Rehearse going live: the real production stack, with stand-ins for the outside services.
#   bash rehearsal/run.sh
# It works in a temporary copy with throwaway secrets, opens no ports, and removes its
# containers and data afterwards. Your .env files and databases are never read.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
native() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else echo "$1"; fi; }
copy="$(mktemp -d)"
step() { echo; echo "== $* ($(($SECONDS))s)"; }

git ls-files --cached --others --exclude-standard -z 2>/dev/null \
  | grep -zvE '\.ipynb$|(^|/)\.env$|secrets\.env$' \
  | while IFS= read -r -d '' file; do [ -f "$file" ] && printf '%s\0' "$file"; done \
  | tar --null --files-from=- --create --file=- | tar --extract --file=- --directory="$copy"
cd "$copy"
sh scripts/setup_server.sh recruit.internal >/dev/null
cat >> .env <<'SETTINGS'
WORKOS_CLIENT_ID=client_rehearsal
OIDC_ISSUER_URL=https://signin.internal
OIDC_JWKS_URL=https://signin.internal/sso/jwks/client_rehearsal
SMTP_HOST=mail.internal
SMTP_PORT=1025
SMTP_USERNAME=tester
SMTP_PASSWORD=rehearsal
SMTP_FROM=RecruitRAG <jobs@recruit.example>
ALERT_WEBHOOK_URL=https://signin.internal/alerts
BACKUP_REMOTE=/offsite
SETTINGS
compose() {
  docker compose --project-name recruitrag-rehearsal --project-directory "$(native "$copy")" \
    --env-file .env --env-file .db-secrets.env -f compose.yaml -f rehearsal/compose.yaml "$@"
}
finish() {
  code=$?
  if [ "$code" != 0 ]; then echo; echo "== Last log lines"; compose logs --no-color --tail 25 api worker workspace proxy backup db migrate signin 2>&1 | cut -c1-400 || true; fi
  compose --profile stranger --profile restore down --volumes --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$copy"
  exit "$code"
}
trap finish EXIT

step "Building the images, one at a time"
for service in migrate workspace stranger; do compose build --quiet "$service"; done
step "Starting the production stack from nothing"
compose up --detach --wait --quiet-pull 2>&1 | grep -vE 'Creating|Created|Starting|Started|Waiting|Healthy|Exited|Running' || true
step "Checking the settings as you would on the server"
compose exec -T api python -m recruitrag.preflight --test-email you@example.com
step "A stranger signs up and hires someone"
compose run --rm -T stranger hire
sql() { compose exec -T db psql -U recruitrag -d recruitrag -v ON_ERROR_STOP=1 -qtAc "$1"; }
sql "INSERT INTO background_jobs (job_id, tenant_id, dedup_key, kind, status, available_at, attempts, created_at)
     SELECT 'rehearsal', min(tenant_id), 'rehearsal', 'unknown', 'queued', now(), 4, now() FROM tenants"
compose run --rm -T stranger alert

step "Losing the database, then restoring the off-site copy"
compose exec -T backup backup
file="$(compose exec -T backup sh -c 'ls /offsite | sort | tail -1' | tr -d '\r')"
require() { case "$2" in *"$1"*) echo "PASS  $3" ;; *) echo "FAIL  $3: $2"; exit 1 ;; esac; }
require "age-encryption.org" "$(compose exec -T backup sh -c "head -c 21 /offsite/$file")" "The off-site copy is encrypted"
refusal="$(compose run --rm -T -v "$(native "$copy/backup-private-key.txt"):/key:ro" restore "$file" /key 2>&1 || true)"
require "Refused" "$refusal" "Restoring over a live database is refused"
compose down 2>/dev/null
docker volume rm recruitrag-rehearsal_recruitrag-postgres recruitrag-rehearsal_recruitrag-backups >/dev/null
compose up --detach --wait db 2>/dev/null
started=$SECONDS
compose run --rm -T -v "$(native "$copy/backup-private-key.txt"):/key:ro" restore "$file" /key 2>&1 | grep -E '^Restored|rror'
echo "PASS  Restored in $((SECONDS - started))s"
compose up --detach --wait 2>/dev/null
compose run --rm -T stranger return
compose exec -T api python -m recruitrag.preflight | grep -vE '^(WARN|$)'
step "Rehearsal passed"
