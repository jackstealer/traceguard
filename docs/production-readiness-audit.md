# TraceGuard production-readiness audit

Date: 2026-12-18. Scope: the whole repository (backend, frontend, Docker stack, docs), read against what a
real deployment with outside users needs, and against what commercial AML / fraud-investigation tools offer
(NICE Actimize, SAS AML, Oracle FCCM, Quantexa, Linkurious, Hawk AI, Unit21, Feedzai, Sardine, Flagright).

Severity:
- **Critical**: will cause an outage, a security breach or data loss in normal use.
- **Major**: users will hit it, or an auditor or security review will reject the deployment.
- **Minor**: friction, hardening or polish.

Status column: **Fixed** = changed in this pass (see "Fix log" at the end). **Open** = documented, not changed.

## 1. Security

| # | Severity | Flaw | Why it matters | Status |
|---|----------|------|----------------|--------|
| S1 | Critical | Login rate limiter keys on `request.client.host`. Behind nginx every request comes from the nginx container IP, so **10 failed logins per minute from anyone lock out every user** of the instance. | One script or one confused user makes the app unusable for everybody (trivial denial of service). | Fixed |
| S2 | Critical | Passwords of 73–128 bytes pass validation but `bcrypt` 5 raises `ValueError` → **HTTP 500 on register**, and such users could never log in. Confirmed by test. | Password managers commonly generate long passphrases. | Fixed |
| S3 | Major | No per-account lockout: an attacker rotating IPs can brute-force one account indefinitely. | Credential stuffing. | Fixed |
| S4 | Major | Login timing differs for unknown vs known usernames (bcrypt only runs for known users) → username enumeration. | Recon for targeted attacks. | Fixed |
| S5 | Major | No way to change your own password, reset someone else's, change a role, or deactivate a user through the API/UI. A leaver keeps access until someone edits the DB. | Joiner/mover/leaver control is a basic audit requirement (SOC 2, ISO 27001, RBI/FATF guidance). | Fixed |
| S6 | Major | JWTs cannot be revoked: a stolen token stays valid for 8 h even after a password change. | Session hijack persists. | Fixed (token version bumps on password change/deactivation/role change) |
| S7 | Major | No multi-factor authentication. Every competitor offers MFA; most regulators expect it for systems holding financial PII. | Single factor for a PII system. | Fixed (TOTP, optional per user) |
| S8 | Major | nginx sends no security headers (CSP, X-Frame-Options, X-Content-Type-Options, Referrer-Policy, Permissions-Policy) and advertises its version. The JWT lives in `localStorage`, so an XSS would leak it; CSP is the main mitigation. | Clickjacking, XSS blast radius. | Fixed |
| S9 | Major | No TLS anywhere in the stack; README tells users to browse `http://`. | Credentials and PII in clear text on any non-local deployment. | Fixed (documented TLS reverse-proxy recipe + HSTS when HTTPS) — terminating TLS still needs your domain/cert |
| S10 | Major | `/docs`, `/redoc`, `/openapi.json` are public in every environment. | Free API map for attackers. | Fixed (off when `ENVIRONMENT=production`) |
| S11 | Minor | Detection failure returns `Detection run failed: <raw exception>` to the client. | Leaks internals (SQL, paths). | Fixed |
| S12 | Minor | First-account bootstrap race: two simultaneous first registrations both become admin. | Unlikely, but an unowned admin is bad. | Fixed |
| S13 | Minor | `CORS_ORIGINS` is hard-coded to localhost in `docker-compose.yml`. | Breaks a real domain or tempts people to set `*`. | Fixed (env-driven) |
| S14 | Minor | Copilot sends transaction facts to an external LLM whenever a key is set, with no explicit consent flag. | Data-residency / DPDP Act / GDPR transfer issue. | Fixed (`LLM_ALLOW_DATA_EGRESS` must also be true) |
| S15 | Minor | `GET /api/users` exposes every username and role to any viewer. | Minor information disclosure. | Open (needed for assignment pickers; acceptable) |
| S16 | Minor | `pytest` and other dev tools ship in the production image. | Larger attack surface. | Fixed (requirements-dev.txt) |
| S17 | Minor | No field-level encryption of PII at rest; relies on disk encryption. | Expected by some bank security reviews. | Fixed (Fernet field encryption of narrations, source metadata and MFA secrets with key rotation; identifiers stay clear for graph analysis, protect them with encrypted volumes) |
| S18 | Minor | No data-level access control: every user sees every dataset. | Fine for one team; not for multiple business units or clients. | Fixed (teams: datasets assigned to a team are visible only to members and admins; 404 for others) |

## 2. Reliability and scalability

| # | Severity | Flaw | Why it matters | Status |
|---|----------|------|----------------|--------|
| R1 | Critical | Detection runs execute inside the HTTP request. nginx cuts the connection at 300 s; on large datasets the browser shows an error while the run is still going, and users retry, stacking parallel runs. | Duplicate runs, confusing failures, worker threads tied up. | Fixed (runs execute in the background; UI polls) |
| R2 | Major | No guard against two runs on the same dataset at once. | Duplicate alert sets, wasted CPU. | Fixed (409 while a run is active) |
| R3 | Major | A run that dies with the process (restart, OOM) stays `running` forever. | Blocks R2's guard and confuses users. | Fixed (stale runs marked failed at startup) |
| R4 | Major | Import confirm and validation load the whole file into pandas in the request (100 MB CSV ≈ 1–2 GB RAM) on a single uvicorn process. | OOM kills the API for everyone. | Partly fixed (memory limit + restart policy, double-confirm guard); streaming import is roadmap |
| R5 | Major | Two concurrent "confirm" clicks on the same import job both run; the second hits the unique constraint → 500. | Visible error, wasted work. | Fixed (row lock + status check) |
| R6 | Major | No database backups. One bad `docker compose down -v` or disk failure loses everything. | Data loss. | Fixed (backup service with daily `pg_dump`, 14-day rotation, restore doc) |
| R7 | Major | No `restart:` policy and no backend healthcheck in compose; a crash stays down. | Outage until someone notices. | Fixed |
| R8 | Minor | Graph cache and rate limiter are per-process memory → cannot run more than one worker/replica correctly. | Horizontal scaling blocked. | Fixed (rate limits in a shared DB table; run claim + worker heartbeats; `WEB_CONCURRENCY` workers). Graph cache stays per worker by design (keyed by dataset version, so never stale) |
| R9 | Minor | Alert filter by account loads all alerts of the dataset into Python. | Slow with 100k+ alerts. | Open |
| R10 | Minor | No metrics endpoint for monitoring (Prometheus/Grafana). | Blind operations. | Fixed (`/api/metrics`) |

## 3. Functional gaps versus competitors

| # | Severity | Gap | Competitor reference | Status |
|---|----------|-----|----------------------|--------|
| F1 | Major | No bulk alert actions (assign / change status for many alerts). Analysts triage hundreds of alerts a day. | Unit21, Hawk AI, Actimize all have bulk triage. | Fixed |
| F2 | Major | No watchlist / sanctions / internal-blocklist screening. Every AML tool screens counterparties against lists. | Flagright, ComplyAdvantage, Actimize WL-X. | Fixed (upload a watchlist, matches become alerts with evidence) |
| F3 | Major | No alert SLA / ageing. Regulators expect alerts to be dispositioned within a policy window (e.g. 30 days to file an STR in India, 30 days for a SAR in the US). | Unit21 SLA timers, Actimize case ageing. | Fixed (due date per alert from priority, overdue filter, overview counter) |
| F4 | Major | No "my queue": analysts cannot see what is assigned to them at a glance. | All case managers. | Fixed (assigned-to-me filter) |
| F5 | Minor | Detection must be started by hand after each import. | Most tools score on ingest. | Fixed (optional auto-run after import) |
| F6 | Minor | Audit log cannot be exported for an auditor. | Standard. | Fixed (CSV export) |
| F7 | Minor | No notifications (email/webhook) for new critical alerts or assignments. | Common. | Fixed (optional webhook) |
| F8 | Minor | No real-time / streaming ingestion API (batch files only). | Feedzai, Sardine, Hawk AI score in real time. | Fixed (`POST /api/v1/score` with scoped, revocable API keys; explained indicators) |
| F9 | Minor | No STR/SAR filing format (FIU-IND FINnet, FinCEN BSA XML). Reports are PDF/CSV only. | Actimize, Oracle FCCM. | Fixed as drafts (pre-filled FIU-IND STR and FinCEN SAR JSON with narrative, deadlines and a fields-to-complete checklist; not an e-filing file) |
| F10 | Minor | No entity resolution across datasets (same person, different account IDs). | Quantexa's core feature. | Fixed (deterministic matching on account, customer and device identifiers with confidence and reasons) |
| F11 | Minor | No four-eyes approval for closing high-priority alerts. | Common bank control. | Fixed (configurable priorities; requester cannot approve; audited) |

## 4. Usability

| # | Severity | Flaw | Status |
|---|----------|------|--------|
| U1 | Minor | Long-running actions (detection) gave no progress; the button simply spun until timeout. | Fixed (status shown while the run is queued/running) |
| U2 | Minor | Users cannot see or manage their own account (password, MFA). | Fixed (Account section in Settings) |
| U3 | Minor | No pagination-size choice and no saved filters on Alerts. | Fixed (25–200 per page and named saved filters, kept in the browser) |
| U4 | Minor | No mobile layout testing; tables overflow on small screens. | Fixed (drawer navigation below 768 px, wrapping header, scrolling tables; phone-width E2E test) |

## 5. Operations and compliance

| # | Severity | Flaw | Status |
|---|----------|------|--------|
| O1 | Major | No documented production deployment (TLS, secrets, backups, restore, upgrade). | Fixed (`docs/deployment.md`) |
| O2 | Minor | Retention purge exists but only runs when an admin clicks it. | Fixed (server purges every `RETENTION_PURGE_HOURS`; one worker at a time via a Postgres advisory lock) |
| O3 | Minor | No privacy notice / lawful-basis record for processing personal data (DPDP Act 2023, GDPR). | Partly fixed (`docs/privacy-and-data-protection.md`: controls and a record-of-processing template; the legal content is the operator's to complete) |

## Roadmap

Items 1–8 of the earlier roadmap and the follow-up list were built on 2026-12-18 (see the fix logs below).
What remains needs outside parties or is a deliberate trade-off:

1. Regulator test submissions (need an institution's credentials): upload a SAR XML with TCC `TBSATEST` to
   FinCEN's User Test system and import its acknowledgement; place FIU-IND's official templates in
   `FINGATE_TEMPLATE_DIR`. The code side of both is done.
2. A shared graph cache (Redis) only if one copy per worker stops fitting in memory.
3. Persisting real-time scored transactions into the dataset.
4. Encrypted (not only signed) SAML assertions.
5. Completing the record of processing (organisational).

## Fix log (2026-12-18)

| Flaw | Change | Where |
|------|--------|-------|
| S1 | uvicorn `--proxy-headers`; nginx overwrites `X-Forwarded-For` with the client address and trusts it only from private/loopback proxies, so limits apply per real client | `backend/Dockerfile`, `frontend/nginx.conf` |
| S2 | Passwords over 72 bytes (or with leading/trailing spaces) rejected with a 422 field message | `app/schemas/auth.py` |
| S3 | Account lockout: 5 failures lock for 15 min (configurable); HTTP 423; admins can unlock | `app/api/auth.py`, `app/api/users.py` |
| S4 | bcrypt check always runs (dummy hash for unknown users); usernames case-insensitive | `app/core/security.py`, `app/api/auth.py` |
| S5 | `PATCH /api/users/{id}` (role, active, email), reset password, reset MFA, own password change; last-admin protection; UI in Settings | `app/api/users.py`, `AdminPanels.tsx` |
| S6 | `token_version` claim; bumped on password change/reset, role change, deactivation, MFA reset | `models/identity.py`, `api/deps.py` |
| S7 | TOTP (RFC 6238) enrolment, two-step login, disable; tested against the RFC vector | `core/security.py`, `api/auth.py`, `LoginPage.tsx` |
| S8 | CSP, X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy, HSTS, `server_tokens off`; API sends `Cache-Control: no-store` | `frontend/nginx.conf`, `app/main.py` |
| S9 | TLS recipe (Caddy) and HSTS | `docs/deployment.md` |
| S10 | Docs at `/api/docs`, disabled when `ENVIRONMENT=production` | `app/main.py` |
| S11 | Generic error to client; detail kept on the run record and in logs | `api/detection.py`, `detection/runner.py` |
| S12 | Postgres advisory lock around registration | `app/api/auth.py` |
| S13 | `CORS_ORIGINS` from `.env` | `docker-compose.yml` |
| S14 | `LLM_ALLOW_DATA_EGRESS` gate | `services/copilot.py` |
| S16 | `requirements-dev.txt` holds test tools | `backend/` |
| R1–R3 | Runs are queued and executed in the background (202 + polling); one active run per dataset (409); interrupted runs marked failed at startup | `detection/runner.py`, `api/detection.py`, `app/main.py`, `AlertsPage.tsx` |
| R4 (part) | Backend memory cap and restart policy | `docker-compose.yml` |
| R5 | Row lock + status check on import confirm; second confirm is a clean 400 | `ingestion/workflow.py` |
| R6 | `backup` service: daily `pg_dump`, 14-day rotation; restore steps | `docker-compose.yml`, `scripts/backup.sh`, `docs/deployment.md` |
| R7 | `restart: unless-stopped`, backend healthcheck, frontend waits for healthy backend | `docker-compose.yml` |
| R10 | `/api/metrics` (Prometheus, token-protected) | `app/api/health.py` |
| F1 | `POST /api/alerts/bulk` (all-or-nothing) + selection bar with select-all | `api/alerts.py`, `AlertsPage.tsx` |
| F2 | Watchlists: add, CSV upload, activate/deactivate, delete; screened on every run; matches are high-priority alerts with evidence and provenance | `api/watchlists.py`, `detection/runner.py`, `AdminPanels.tsx` |
| F3 | `due_at` per alert from priority SLA (7/14/30 days, configurable), overdue filter, Due column, Overview counter, back-filled for old alerts | migration `0003`, `services/investigation.py`, `analytics.py` |
| F4 | "Assigned to me" filter (`mine=true`) | `api/alerts.py`, `AlertsPage.tsx` |
| F5 | Per-dataset "run detection after each import" | `api/datasets.py`, `AdminPanels.tsx` |
| F6 | `GET /api/audit/export.csv` (admin; formula-injection safe) + download button | `api/alerts.py`, `AdminPanels.tsx` |
| F7 | `NOTIFY_WEBHOOK_URL`: run summary with high-priority/watchlist alert IDs, and assignments (IDs only, no transaction data) | `services/notify.py` |
| U1, U2 | Run progress shown while queued/running; My account panel | `AlertsPage.tsx`, `AdminPanels.tsx` |
| O1 | Production deployment guide | `docs/deployment.md` |

Verification: backend test suite (including the new `tests/test_hardening.py`, 11 tests), frontend typecheck,
unit tests and production build, Playwright E2E, and a rebuilt Docker stack (migration 0003 applied on
PostgreSQL, backup written, security headers served).

## Fix log, second pass (2026-12-18)

| Item | Change | Main files |
|---|---|---|
| S18 dataset access | Teams; datasets optionally assigned to a team; a router-level guard checks every `dataset_id` in path or query; object routes (alerts, runs, transactions, investigations, reports, experiments, accounts) check their dataset; lists are filtered | `services/access.py`, `api/teams.py`, all `api/*.py` |
| R8 multi-worker | DB fixed-window rate limiter; atomic queued→running claim; heartbeat thread; stale detection by heartbeat instead of "everything at startup" | `core/ratelimit.py`, `detection/runner.py` |
| R4 streaming import | Files are validated and imported in 50,000-row chunks inside one transaction; row numbers and duplicate checks span chunks | `ingestion/files.py`, `validation.py`, `workflow.py`, `importer.py` |
| F8 real-time scoring | `POST /api/v1/score` (X-API-Key, scope `score`, optional dataset binding, 600/min per key); 8 explained indicators; admin key management | `services/realtime.py`, `api/integrations.py` |
| F9 STR/SAR | `format: "str" | "sar"` on report generation; JSON drafts organised like the forms, with narrative, indicative deadline, warnings and `fields_to_complete` | `services/regulatory.py`, `services/reports.py` |
| F10 entity resolution | `GET /api/accounts/{id}/matches` | `services/entities.py` |
| F11 four-eyes | Closing a high-priority alert records a pending request; another reviewer approves or rejects via `POST /api/alerts/{id}/closure` | `services/investigation.py`, `api/alerts.py` |
| SSO | OIDC authorization code + PKCE, JWKS signature check, nonce/state, domain allow-list, just-in-time accounts, account linking on verified email | `api/sso.py` |
| Schema | Migration `0004` (teams, team_members, api_keys, rate_limit_counters, datasets.team_id, users.oidc_*, alerts four-eyes columns, detection_runs.heartbeat_at) | `migrations/versions/0004_*.py` |

Verification: 54 backend tests pass (9 new in `tests/test_roadmap.py`, including an OIDC flow against a
locally generated RSA key and a chunk-boundary import); frontend type check, unit test and build pass.

## Fix log, third pass (2026-12-18)

| Item | Change | Main files |
|---|---|---|
| S17 field encryption | `EncryptedText` / `EncryptedJSON` column types (Fernet, `enc:v1:` prefix, key list for rotation); `python -m app.encrypt_data` re-encrypts in batches; migration `0005` turns the columns into text | `core/crypto.py`, `encrypt_data.py`, `models/data.py`, `models/identity.py` |
| SAML 2.0 | SP-initiated login, metadata endpoint, signature check with the IdP certificate (signxml), only signed content read, issuer/audience/recipient/time/InResponseTo checks, assertion replay block | `api/saml.py` |
| One-time SSO hand-off | Hand-off tokens carry a `jti` recorded on first use; a second exchange is refused | `api/sso.py`, `core/ratelimit.py` |
| O2 scheduled purge | Background task in the API lifespan; advisory lock so only one worker purges | `main.py`, `services/datasets.py` |
| U3 / U4 | Alerts page size and saved filters; responsive shell with drawer | `AlertsPage.tsx`, `AppLayout.tsx` |
| O3 | Privacy controls and record-of-processing template | `docs/privacy-and-data-protection.md` |

## Fix log, fourth pass (2026-12-18)

| Item | Change | Main files |
|---|---|---|
| F9 e-filing (US) | FinCEN SAR batch XML (FormTypeCode SARX, guide v1.6): transmitter, contact, filer, contact office, institution and subject parties, activity classification, 4,000-character narrative blocks, root counts. Every file is validated against FinCEN's published batch schema (vendored in `efiling_xsd/fincen`) before it is stored | `services/efiling.py` |
| F9 e-filing (India) | FIU-IND FINGate 2.0 bank STR pack: KC1/KC2 KYC, GT1 transactions (INR conversion), GS1 grounds of suspicion (fund flow, tagging, 20,000-character narration), manifest; PAN, PIN and mandatory-field checks | `services/efiling.py` |
| Filing workflow | Officer form generated from the field list, saved encrypted per investigation (`investigations.filing_data`, migration `0006`); generation refuses an incomplete filing with a list of what is missing (HTTP 422) | `api/insights.py`, `FilingPanel.tsx` |
| SCIM 2.0 | `/api/scim/v2` Users and Groups (= teams): list with `eq` filters and paging, create, replace, PatchOp (Okta and Entra forms), deactivate on DELETE, discovery endpoints. Bearer API key with the `scim` scope. Admin role cannot be granted and the last admin cannot be deactivated from the directory | `api/scim.py`, `AdminPanels.tsx` |

## Fix log, fifth pass (2026-12-19)

| Item | Change | Main files |
|---|---|---|
| FinCEN business rules | Checks mirrored from Attachment A of the SAR XML guide: G16 TCC format (P... or TBSATEST), C21 invalid TIN strings, C16/C17/C12 ZIP, country and state, B24-B26 dates, B18 prior BSA ID | `services/efiling.py` |
| FinCEN acknowledgement | Import of the batch acknowledgement XML (entity-safe parser): BSA ID, status and error list stored on the report (migration `0007`) | `api/insights.py`, `FilingPanel.tsx` |
| FINGate templates | `FINGATE_TEMPLATE_DIR`: KC1/KC2/GT1 written under the official template headers, mapping reported in the manifest | `services/efiling.py` |
| SCIM | DELETE hides the user (404) and re-create restores it; weak ETags with If-Match (412) and If-None-Match (304); `/Bulk` with bulkId references and failOnErrors; `excludedAttributes` | `api/scim.py` |
| Okta live test | User create, update, deactivate and group push verified against a live Okta org; `roles` no longer echoed in User responses (Okta rejected the complex form) | `api/scim.py` |
