#!/bin/bash
# Restore one backup into a new, empty database.
#   restore <backup file name> <private key file>
set -euo pipefail
file="/backups/$(basename "${1:?Name the backup file}")"
key="${2:?Give the private key file}"
if [ ! -f "$file" ] && [ -n "${BACKUP_REMOTE:-}" ]; then
  rclone copy "$BACKUP_REMOTE/$(basename "$file")" /backups
fi
[ -f "$file" ] || { echo "Not found: $(basename "$file")" >&2; exit 1; }
tables="$(psql --tuples-only --no-align --command "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")"
if [ "$tables" != "0" ]; then
  echo "Refused: this database already has data. Restore into an empty one, so nothing is overwritten." >&2
  exit 1
fi
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
age --decrypt --identity "$key" --output "$work/db.dump" "$file"
# Owners and grants are kept: without them the app's restricted users could not read anything.
# A single transaction means a failed restore leaves the database empty.
pg_restore --exit-on-error --single-transaction --dbname "$PGDATABASE" "$work/db.dump"
echo "Restored $(basename "$file")."
