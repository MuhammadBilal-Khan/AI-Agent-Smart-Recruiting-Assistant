#!/bin/bash
# Encrypted PostgreSQL backups. The server holds only the public key, so a
# stolen server or backup folder cannot be used to read them.
set -euo pipefail
: "${BACKUP_PUBLIC_KEY:?Set BACKUP_PUBLIC_KEY}"
interval_hours="${BACKUP_INTERVAL_HOURS:-24}"
keep_days="${BACKUP_KEEP_DAYS:-14}"

once() {
  local file="/backups/recruitrag-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
  # A failed dump fails the whole pipe, so a partial file is never kept or uploaded.
  if ! pg_dump --format=custom | age --recipient "$BACKUP_PUBLIC_KEY" --output "$file.part"; then
    rm -f "$file.part"
    return 1
  fi
  mv "$file.part" "$file" || return 1
  if [ -n "${BACKUP_REMOTE:-}" ]; then
    rclone copy "$file" "$BACKUP_REMOTE" || return 1
    rclone delete --min-age "${keep_days}d" --include 'recruitrag-*.dump.age' "$BACKUP_REMOTE" || return 1
  fi
  find /backups -name 'recruitrag-*.dump.age' -mtime "+$keep_days" -delete
  touch /state/last-success
  echo "Backup finished: $(basename "$file") ($(stat -c %s "$file") bytes)"
}

if [ "${1:-}" != "--forever" ]; then
  once
  exit
fi
while true; do
  if once; then
    sleep "$((interval_hours * 3600))"
  else
    echo "Backup FAILED. Trying again in 15 minutes." >&2
    sleep 900
  fi
done
