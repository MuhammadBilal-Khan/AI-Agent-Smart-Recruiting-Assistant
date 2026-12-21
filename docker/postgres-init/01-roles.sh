#!/bin/sh
set -eu

: "${POSTGRES_APP_PASSWORD:?Set POSTGRES_APP_PASSWORD}"
: "${POSTGRES_RETENTION_PASSWORD:?Set POSTGRES_RETENTION_PASSWORD}"
: "${POSTGRES_PROVISIONING_PASSWORD:?Set POSTGRES_PROVISIONING_PASSWORD}"

psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  --set=app_password="$POSTGRES_APP_PASSWORD" \
  --set=retention_password="$POSTGRES_RETENTION_PASSWORD" \
  --set=provisioning_password="$POSTGRES_PROVISIONING_PASSWORD" \
  --set=database_name="$POSTGRES_DB" \
  --file=/docker-entrypoint-initdb.d/roles.sql.template
