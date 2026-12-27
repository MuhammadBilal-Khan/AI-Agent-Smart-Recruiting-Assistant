# Going live

What to open, in what order, and how to know it worked. Plan about half a day, plus waiting for DNS.

```mermaid
flowchart LR
  P[People and candidates] -->|HTTPS| C[Caddy entrance]
  C --> W[Workspace]
  W --> A[API]
  A --> D[(PostgreSQL)]
  K[Worker] --> D
  K -->|STARTTLS| M[Your email provider]
  W -->|sign-in| S[WorkOS]
  B[Backup] --> D
  B -->|encrypted| O[Off-site storage]
  U[Uptime monitor] -->|/status| C
```

## 1. Open these accounts

| What | Why | You need from it |
|---|---|---|
| Domain | The address customers see | Access to its DNS settings |
| Linux server, 2 CPUs and 4 GB memory, with Docker | Runs everything | Its IP address |
| WorkOS | Sign-up and sign-in | Client ID |
| Email provider with SMTP | Invitations and offers | Host, port, user name, password |
| S3-compatible storage | Backups that survive losing the server | Bucket, endpoint, key pair |
| Uptime monitor | Tells you when the server itself is down | Nothing |
| Stripe | Later, when you charge | Keys and a webhook secret |

## 2. Point the domain at the server

1. Add a DNS `A` record for `app.yourcompany.com` with the server's IP address.
2. In the server's firewall, allow only SSH, 80 and 443.
3. With your email provider, verify the sending domain and add its SPF, DKIM and DMARC records. Without them, invitations land in spam.

## 3. Set up sign-in in WorkOS

1. Add the redirect address `https://app.yourcompany.com/auth/callback`, and set the sign-out address to `https://app.yourcompany.com/`.
2. Require email verification for sign-up.
3. Under **Authentication → Features → JWT Template**, save this template. The placeholders have no quotes around them:

   ```
   {
     "email": {{ user.email }},
     "email_verified": {{ user.email_verified }}
   }
   ```

Without step 3, people can sign in but cannot create a company, and you get an alert that says so. WorkOS documents this syntax, but not how true and false values come out, so check it with the first real sign-up in step 6.

## 4. Create the settings on the server

```bash
git clone <your repository> recruitrag && cd recruitrag
sh scripts/setup_server.sh app.yourcompany.com
```

This writes `.env`, `.db-secrets.env` and `backup-private-key.txt` with fresh secrets. **Copy all three to a password manager now, then delete `backup-private-key.txt` from the server.** Without `DATA_ENCRYPTION_KEY` applicant records cannot be read, and without the private key backups cannot be opened. Nobody can recover either for you.

Then edit `.env`: `WORKOS_CLIENT_ID`, the `SMTP_` lines, `ALERT_EMAIL`, and the `BACKUP_` lines. During a private pilot, also set `OIDC_ALLOWED_EMAIL_DOMAINS` to your pilots' domains. Leave it empty when anyone may sign up.

## 5. Start and check

```bash
docker compose --env-file .env --env-file .db-secrets.env up --build --detach --wait
docker compose --env-file .env --env-file .db-secrets.env exec api python -m recruitrag.preflight --test-email you@yourcompany.com
```

The check names anything that is missing. Fix every `FAIL`, and read every `WARN`. Make sure the test email is in your inbox and not in spam.

Point the uptime monitor at `https://app.yourcompany.com/status`.

## 6. Prove it

Milestone 2 is done when these are all true on the live server:

- [ ] Someone who has never seen RecruitRAG signs up, publishes a job and hires a test candidate while you say nothing.
- [ ] The candidate's emails arrive in Gmail and Outlook inboxes, and the calendar invitation opens.
- [ ] You restore last night's off-site backup onto a second, temporary server, using the steps in [operations-runbook.md](operations-runbook.md).
- [ ] You stop the worker for 20 minutes and the uptime monitor tells you: `docker compose --env-file .env --env-file .db-secrets.env stop worker`, then `start worker`.

## Updating

```bash
docker compose --env-file .env --env-file .db-secrets.env exec backup backup
git pull
docker compose --env-file .env --env-file .db-secrets.env up --build --detach --wait
```

Expect up to a minute of downtime. Run `bash rehearsal/run.sh` on your own computer before each update.

## Known limits

- **One server.** If it fails, the service is down until you restore, and you can lose up to `BACKUP_INTERVAL_HOURS` of data. Lower that number as customers arrive, and move PostgreSQL to a managed service with point-in-time recovery before the first paying customer.
- **Erasure and backups.** An erased candidate stays in existing backups until `BACKUP_KEEP_DAYS` passes. State that period in your privacy notice.
- **Shared sending address.** Every company's candidates get email from your `SMTP_FROM`. One company sending unwanted mail harms delivery for all of them, so approve who signs up until there are per-company sending limits.
- **Attached files** from candidates are not scanned for viruses.
