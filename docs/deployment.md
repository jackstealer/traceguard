# Deploying TraceGuard for real users

This guide takes the Docker Compose stack from "works on my laptop" to a server other people sign in to.
Read [production-readiness-audit.md](production-readiness-audit.md) first for the known limits.

## 1. Server

- Linux VM with 4 vCPU, 8 GB RAM and 50 GB of encrypted disk is enough for datasets of a few million transactions.
- Install Docker Engine and the Compose plugin.
- Open only ports 80 and 443 to the internet. Postgres (5432) and the API (8000) are bound to `127.0.0.1` by the compose file and must stay that way.

## 2. Secrets and settings

```sh
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # run twice: POSTGRES_PASSWORD and JWT_SECRET
```

Set in `.env`:

| Variable | Production value |
|----------|------------------|
| `ENVIRONMENT` | `production` (turns off `/api/docs`) |
| `POSTGRES_PASSWORD`, `JWT_SECRET` | the generated values; never reuse the examples |
| `CORS_ORIGINS` | `["https://your-domain"]` |
| `LLM_API_KEY` / `LLM_ALLOW_DATA_EGRESS` | leave empty / `false` unless your data-protection review allows sending case facts to the LLM provider |
| `NOTIFY_WEBHOOK_URL` | optional Slack/Teams/n8n incoming webhook |
| `METRICS_TOKEN` | optional, a long random string for Prometheus |

Changing `JWT_SECRET` later signs everybody out; that is the emergency "revoke all sessions" switch.

## 3. TLS (required)

TraceGuard handles personal and financial data, so serve it over HTTPS only. Put a TLS reverse proxy in front of
the `frontend` container (which listens on `127.0.0.1:8080`). Caddy does certificates automatically:

```
# /etc/caddy/Caddyfile
traceguard.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Caddy sends `X-Forwarded-For`; the bundled nginx trusts it from private and loopback addresses, so login
rate limiting and account lockout see the real client IP. If your proxy runs elsewhere on a public address,
add its IP to the `set_real_ip_from` lines in `frontend/nginx.conf`.

## 4. Start

```sh
docker compose up -d --build
docker compose ps          # db, backend, frontend and backup should be "healthy"/"running"
```

Open the site and create the first account: it becomes the administrator. Then, in **Settings**:

1. Turn on two-factor authentication for the admin account (**My account → Set up authenticator app**).
2. Create named accounts for each person with the least role they need. Never share accounts.
3. Review detection rules and scoring weights for your institution's risk appetite.
4. Optionally load screening lists under **Watchlists & screening**.

## 5. Backups and restore

The `backup` service writes `pg_dump` files to the `backups` volume every 24 h and keeps 14 days.
Copy them off the server (object storage, another site) — a backup on the same disk is not a backup.
On AWS, `backend/scripts/backup-s3.sh` does this every 6 hours: it sends a database dump and the uploaded files to the
private bucket `traceguard-backups-ACCOUNT-REGION`, kept for 35 days. `deploy.sh` sets it up. The server can add backups but
cannot read or delete them, so restore with your own AWS sign-in. Nothing alerts you if a backup fails; check with:

```bash
systemctl list-timers traceguard-backup.timer; journalctl -u traceguard-backup -n 20   # on the server
aws s3 ls s3://traceguard-backups-ACCOUNT-REGION --recursive | tail                    # with your AWS sign-in
```

Encrypted fields also need `DATA_ENCRYPTION_KEYS`, which is not in the backup. `deploy.sh` stores it in SSM Parameter Store
as `/traceguard/data-encryption-key`. Restore `files.tar.gz` with
`docker compose exec -T backend tar -C /data -xz < files.tar.gz`.


```sh
# list
docker compose exec backup ls -lh /backups
# copy the newest out
docker compose cp backup:/backups/traceguard-YYYYMMDDTHHMMSSZ.dump ./
# restore into the running database (destroys current data in it)
docker compose exec -T db pg_restore --clean --if-exists --no-owner -U traceguard -d traceguard < traceguard-YYYYMMDDTHHMMSSZ.dump
docker compose restart backend
```

Uploaded source files live in the `appdata` volume; back it up too if you need to re-validate old imports.
Test a restore on a spare machine at least once a quarter.

### Managed database (Amazon RDS)

`docker-compose.rds.yml` replaces the `db` container with an RDS PostgreSQL instance, over TLS with the server certificate
checked. Keep the instance private, with a security group that admits only the app server. To switch:

1. Create the instance with the same major version as the `db` image, database name `traceguard` and user `traceguard`.
2. On the server: `curl -o rds-ca.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem`.
3. Stop `backend`, dump the `db` container, and restore the dump into RDS with `pg_restore --exit-on-error --no-owner`.
4. Add `COMPOSE_FILE=docker-compose.yml:docker-compose.rds.yml`, `DB_HOST` and `DB_PASSWORD` to `.env`, run
   `docker compose up -d`, then `docker stop` the old `db` container. Its `pgdata` volume is kept.

With RDS, run the restore command above through the `backup` container, with `--single-transaction` and `-d traceguard`,
because there is no `db` container. The `backup` and S3 copies keep working.

## 6. Upgrades

```sh
docker compose exec backup sh -c 'pg_dump --format=custom -f /backups/pre-upgrade.dump'
git pull   # or copy the new release
docker compose up -d --build   # migrations run automatically on backend start
```

## 7. Monitoring

- `GET /api/health` returns 200 when the API and database are up (503 otherwise); point an uptime checker at it.
- With `METRICS_TOKEN` set, Prometheus can scrape `/api/metrics` with `Authorization: Bearer <token>`:
  request and 5xx counters, open and overdue alerts, active and failed detection runs.
- Logs are JSON lines on stdout (`docker compose logs backend`); ship them to your log platform.

## 8. Retention

Set a retention period per dataset. Expired datasets are removed when an admin presses **Purge expired** in
Settings, or on a schedule:

```sh
# crontab: daily at 02:00, using an admin's token obtained from POST /api/auth/login
0 2 * * * curl -fsS -X POST -H "Authorization: Bearer $TG_ADMIN_TOKEN" https://traceguard.example.com/api/datasets/purge-expired
```

## 9. Known limits

- One backend process: the rate limiter and graph cache live in memory, so do not scale to several replicas.
- Imports are processed in memory; the container is capped by `BACKEND_MEM_LIMIT` (default 4 GB). Split
  very large files (over ~5 million rows) into several uploads.
- All signed-in users see all datasets. Run separate instances for separate clients or business units.

## Scaling, SSO and filings (added 2026-12-18)

- **Workers**: `WEB_CONCURRENCY` (default 2) uvicorn processes. Rate limits, account lockouts and detection-run
  claims live in Postgres, so any number of workers or replicas behave as one. Each worker keeps its own graph
  cache: budget roughly one copy of your largest dataset per worker in `BACKEND_MEM_LIMIT`.
- **Interrupted runs**: a detection run whose worker dies stops sending heartbeats and is marked failed after
  2 minutes (or 10 minutes if it never started). Users can then start it again.
- **Large files**: imports are processed in 50,000-row chunks, so memory no longer grows with file size
  (the upload limit `MAX_UPLOAD_MB` still applies).
- **SSO (OIDC)**: register a web application with your identity provider, redirect URI
  `https://<host>/api/auth/oidc/callback`, scopes `openid email profile`. Set `OIDC_ISSUER`, `OIDC_CLIENT_ID`,
  `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`; optionally `OIDC_ALLOWED_DOMAINS` and `OIDC_DEFAULT_ROLE`.
  Examples of issuers: Entra ID `https://login.microsoftonline.com/<tenant-id>/v2.0`, Okta
  `https://<org>.okta.com`, Google `https://accounts.google.com`, Keycloak `https://<host>/realms/<realm>`.
- **Google sign-in**: create the admin account first. In Google Cloud Console, configure the OAuth consent screen
  (External) and publish it: while it is in Testing, only listed test users can sign in. Then create an OAuth client of
  type Web application with the redirect URI above. Put this in the server's `.env` and recreate the backend container:
  `OIDC_ISSUER=https://accounts.google.com`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and `OIDC_REDIRECT_URI`.
  Anyone with a Google account can then request an account; an admin approves it under **Users & roles**. An approved
  viewer can read every dataset that is not restricted to a team. If you set `OIDC_ALLOWED_DOMAINS`, only those domains
  can sign in and their users skip approval. `OIDC_AUTO_CREATE=false` turns off new accounts.
- **Filing drafts**: set `REPORTING_ENTITY_NAME`, `REPORTING_ENTITY_ID`, `REPORTING_ENTITY_COUNTRY` and the
  `PRINCIPAL_OFFICER_*` values so STR/SAR drafts are pre-filled.
- **Four-eyes**: `FOUR_EYES_PRIORITIES=high` (default). `high,medium` widens it; empty turns it off.

## SAML, encryption and retention (added 2026-12-18)

- **SAML 2.0**: give your IdP the metadata at `https://<host>/api/auth/saml/metadata` (or the ACS URL
  `https://<host>/api/auth/saml/acs` and the entity ID). Set `SAML_IDP_ENTITY_ID`, `SAML_IDP_SSO_URL`,
  `SAML_IDP_CERT` (PEM, `\n` for newlines) and `SAML_ACS_URL`. The IdP must sign the assertion or the
  response; send the email as NameID or an `email` attribute. Encrypted assertions are not supported.
- **Field encryption**: see `docs/privacy-and-data-protection.md` for key generation, the one-off
  `python -m app.encrypt_data` run and rotation. Keep the keys out of database backups.
- **Retention**: datasets with a retention period are deleted automatically every `RETENTION_PURGE_HOURS`
  (default 6). Set 0 to purge only from the UI.

## SCIM provisioning and e-filing (added 2026-12-18)

- **SCIM 2.0**: in Settings > API keys create a key with use "SCIM provisioning". In your directory
  (Okta: SCIM 2.0 app, "HTTP Header" auth; Entra ID: enterprise app > Provisioning) set the tenant URL to
  `https://<host>/api/scim/v2` and the secret token to the key. Users get `OIDC_DEFAULT_ROLE` unless the
  directory sends `roles[].value` of viewer, reviewer or investigator. Admin is granted in TraceGuard only.
  Deactivating or deleting a user in the directory signs them out at once; the account is kept for the
  audit trail. Groups become teams; a group that owns datasets cannot be deleted from the directory.
  Users created by SCIM have a random password and sign in through OIDC or SAML. A user deleted in the
  directory disappears from SCIM (404) and is restored if the directory creates the same userName again.
  ETags (`If-Match` / `If-None-Match`), `/Bulk` (100 operations, 1 MB) and `excludedAttributes` are supported.
  Tested live against Okta ("SCIM 2.0 Test App (Header Auth)"): Base URL needs a trailing slash
  (`https://<host>/api/scim/v2/`) and the API Token field must hold `Bearer <key>`. `roles` is accepted on
  create/update but not returned, because Okta stores it as a string array and fails the assignment otherwise.
- **E-filing**: on an investigation, choose E-file. FinCEN SAR XML needs your Transmitter Control Code
  (TCC) and EIN; FIU-IND packs need KYC details from your core system. Run the first file through the
  regulator's test environment or template before live use.
  - FinCEN: files are checked against FinCEN's schema and its main business rules (TCC format, invalid
    TIN strings, ZIP/state/country formats, date order). For the BSA E-Filing User Test system use the
    TCC `TBSATEST`. Import the acknowledgement XML FinCEN returns (E-file panel) to record the BSA ID and errors.
  - FIU-IND: set `FINGATE_TEMPLATE_DIR` to a folder holding the official bulk templates (`KC1.csv`,
    `KC2.csv`, `GT1.csv`, header row is enough). Packs then use those exact headers; `manifest.json`
    lists template columns left blank and TraceGuard columns the template lacks. Set `REPORTING_ENTITY_*` and
  `PRINCIPAL_OFFICER_*` so the forms are pre-filled.

## AWS (one instance behind CloudFront)

`deploy/aws/deploy.sh` runs the same Docker Compose stack on one EC2 instance and puts CloudFront in front for
HTTPS on a `*.cloudfront.net` address. Sign in to the AWS CLI first (`aws login`), then from the repository root:

    bash deploy/aws/deploy.sh                     # ap-south-1, t3.small, 30 GB encrypted gp3
    REGION=us-east-1 INSTANCE_TYPE=t3.medium bash deploy/aws/deploy.sh

- Port 8080 is open to CloudFront's origin-facing addresses only; there is no SSH. Use SSM Session Manager.
- First boot writes a production `.env` with fresh secrets. It stores the data-encryption key in SSM Parameter
  Store at `/traceguard/data-encryption-key`, and the first admin's password at `/traceguard/admin-password`.
  The admin is created locally before the site is reachable, so the first visitor cannot claim it.
- Re-running the script ships new code to the same instance. `deploy/aws/teardown.sh` removes everything
  except the data volume (`DELETE_DATA=yes` removes that too).
- Cost at list price is roughly USD 20 a month (t3.small, 30 GB gp3, light CloudFront traffic).
- Backups are copied to S3 every 6 hours (section 5), so losing the server can lose up to 6 hours of work.
- For your own domain, add an ACM certificate in us-east-1 and an alternate domain name on the distribution.

### Without CloudFront (new or unverified AWS accounts)

New accounts may get `AccessDenied ... Your account must be verified before you can add new CloudFront
resources` from `deploy.sh`; the instance is already running at that point. Serve HTTPS from the instance
instead: open TCP 80 and 443 in the `traceguard-web` security group, then over SSM run Caddy, which gets a
Let's Encrypt certificate for `<public-ip-with-dashes>.sslip.io`:

    mkdir -p /opt/caddy && printf '<ip-dashed>.sslip.io {\n\treverse_proxy 127.0.0.1:8080\n}\n' > /opt/caddy/Caddyfile
    docker run -d --name caddy --restart unless-stopped --network host \
      -v /opt/caddy/Caddyfile:/etc/caddy/Caddyfile:ro -v caddy_data:/data caddy:2

The public IP changes if the instance is stopped and started; attach an Elastic IP (free while the instance runs)
to keep the address.
