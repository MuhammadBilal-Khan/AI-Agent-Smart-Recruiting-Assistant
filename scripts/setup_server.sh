#!/bin/sh
# Create the production settings files with fresh secrets. Never replaces existing ones.
#   sh scripts/setup_server.sh app.yourcompany.com
set -eu
cd "$(dirname "$0")/.."
domain="${1:?Usage: sh scripts/setup_server.sh app.yourcompany.com}"
case "$domain" in
  *[!A-Za-z0-9.-]*|*..*|.*|-*) echo "Give only the domain, for example app.yourcompany.com" >&2; exit 1 ;;
esac
for file in .env .db-secrets.env backup-private-key.txt; do
  if [ -e "$file" ]; then echo "$file already exists. Nothing was changed." >&2; exit 1; fi
done
umask 077
random() { head -c "$1" /dev/urandom | base64 | tr -d '\n' | tr '+/' "$2"; }

docker build --quiet --tag recruitrag-backup docker/backup >/dev/null
docker run --rm recruitrag-backup age-keygen > backup-private-key.txt 2>/dev/null
public_key="$(sed -n 's/^# public key: //p' backup-private-key.txt)"
[ -n "$public_key" ] || { rm -f backup-private-key.txt; echo "The backup key could not be created." >&2; exit 1; }

# A Fernet key is 32 random bytes in URL-safe base64.
sed -e "s|^RECRUITRAG_DOMAIN=.*|RECRUITRAG_DOMAIN=$domain|" \
    -e "s|^WORKOS_COOKIE_PASSWORD=.*|WORKOS_COOKIE_PASSWORD=$(random 36 'ab')|" \
    -e "s|^DATA_ENCRYPTION_KEY=.*|DATA_ENCRYPTION_KEY=$(random 32 '\-_')|" \
    -e "s|^BACKUP_PUBLIC_KEY=.*|BACKUP_PUBLIC_KEY=$public_key|" \
    .env.production.example > .env
for name in POSTGRES_PASSWORD POSTGRES_APP_PASSWORD POSTGRES_RETENTION_PASSWORD POSTGRES_PROVISIONING_PASSWORD; do
  echo "$name=$(random 33 'ab')"
done > .db-secrets.env

cat <<DONE
Created .env, .db-secrets.env and backup-private-key.txt.

Before going further, copy these somewhere safe that is NOT this server:
  - DATA_ENCRYPTION_KEY from .env (without it, applicant records cannot be read)
  - backup-private-key.txt (without it, backups cannot be opened)
Then delete backup-private-key.txt from this server.

Next: fill in the WorkOS and email settings in .env. See docs/go-live.md.
DONE
