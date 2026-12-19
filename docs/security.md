# Security and Privacy Review

Review date: 2026-12-12. Scope: the code in this repository.

| Control | Implementation | Status |
|---|---|---|
| Password hashing | bcrypt with a per-password salt (`app/core/security.py`) | Done |
| Authentication | JWT bearer tokens, HS256, 8 h expiry. The secret is required at startup and must be at least 32 characters; there is no default | Done |
| Account bootstrap | Open registration only while no user exists. After that only admins create users | Done |
| RBAC | `require_role()` dependency on every mutating route. Viewers cannot open investigations. Only authors (or admins) can edit their notes | Done, tested |
| Rate limiting | Login: 10 requests/min per client IP. Copilot: 30 requests/min. In-memory sliding window | Done (single process) |
| Input validation | Pydantic models with length limits on every body. Rule parameter edits are type-checked against the current version | Done |
| SQL injection | SQLAlchemy ORM / bound parameters only. No string-built SQL | Done |
| File uploads | Extension allow-list, `MAX_UPLOAD_MB` cap enforced while streaming, Parquet magic-byte check, content-hash file names (the client file name is never used as a path), all CSV cells read as strings | Done, tested |
| CSV export injection | Cells starting with `= + - @` or tab/CR are prefixed with `'` | Done, tested |
| XSS | React escapes output. Copilot answers render as plain text. PDF text is escaped before ReportLab markup | Done |
| Logging | JSON logs contain request metadata only (method, path, status, duration). Bodies and transaction data are never logged | Done |
| Secrets | `.env` only (git-ignored). `.env.example` has placeholders. Compose fails if `POSTGRES_PASSWORD` or `JWT_SECRET` is missing | Done |
| Network exposure | Compose binds Postgres, the API and the UI to 127.0.0.1 only | Done |
| Audit trail | Logins, user creation, uploads, validation, imports, deletions, rule and scoring edits, detection runs, alert changes, feedback, notes (with the previous text on edit), conclusions, reports and evaluations | Done, tested |
| Retention | Per-dataset `retention_days` and an admin purge. Deletion removes data and automated results; human investigation records are kept and flagged | Done |
| Pseudonymity | Only source account, customer and device identifiers are stored. No names or other PII fields in the schema | Done |
| Label leakage | Detection, scoring and graph code cannot import simulation or evaluation modules (AST test) | Done, tested |
| LLM safety | Optional. Sends only retrieved facts. Output is rejected if it cites unknown records or uses disallowed language. Decision requests are refused before retrieval | Done, tested |

## Residual risks and recommendations

- JWTs are stored in `localStorage` (an XSS-exposure trade-off for a local tool). For multi-user
  deployments, move to httpOnly cookies with CSRF protection.
- There is no token revocation list. Deactivating a user blocks access at the next request (the user
  is checked on every request), but an issued token stays valid until it expires if the user stays
  active.
- The rate limiter and graph cache are per process. Use Redis behind several workers.
- HTTPS is not terminated by the bundled nginx. Put TLS in front of it outside localhost.
- Docker images run as a non-root user (backend). The nginx image uses the stock configuration.

## Update 2026-12-18: production hardening

See [production-readiness-audit.md](production-readiness-audit.md) for the full list. In short:

- **Authentication**: bcrypt with a 72-byte input limit enforced at validation; constant-time login path for
  unknown users; case-insensitive usernames; per-account lockout (5 failures → 15 min, HTTP 423) on top of the
  per-IP limit; optional TOTP second factor with a separate 5-minute MFA token that cannot be used as an access token.
- **Sessions**: JWTs carry a `tv` (token version) claim checked on every request. Password change/reset, role change,
  deactivation and MFA reset bump it, revoking existing sessions. Rotating `JWT_SECRET` revokes all sessions.
- **Proxy and IPs**: uvicorn trusts `X-Forwarded-For`, which nginx overwrites with the client address (trusting an
  upstream value only from private/loopback proxies), so rate limits cannot be bypassed by header spoofing from
  the internet.
- **Browser**: CSP (`script-src 'self'`, `frame-ancestors 'none'`), X-Frame-Options, nosniff, Referrer-Policy,
  Permissions-Policy and HSTS from nginx; `Cache-Control: no-store` on API responses. The access token is in
  localStorage, so the CSP is the main XSS control; keep it strict.
- **Data egress**: the copilot only contacts an external LLM when `LLM_ALLOW_DATA_EGRESS=true`; webhooks carry IDs
  and counts, never transaction details.
- **Operations**: API docs off in production, dev tools out of the image, nightly backups, metrics behind a token.

Still open: field-level PII encryption, dataset-level access control, SSO, shared rate-limit store for multiple workers.

## Update 2026-12-18 (second pass): access control, SSO, integrations

- **Dataset access**: team-scoped datasets; a router-level guard checks every `dataset_id` parameter and each
  object route checks its parent dataset. Hidden resources answer 404 so their existence is not disclosed.
- **SSO**: OIDC authorization code flow with PKCE (S256), `state` bound to an HttpOnly, SameSite=Lax cookie,
  `nonce` check, ID-token signature verified against the provider JWKS (RS/PS/ES algorithms only, never `none`
  or HMAC), issuer, audience and expiry checked. The browser receives only a 2-minute single-purpose token in the
  URL fragment (not sent to servers or logs), exchanged for a session. Existing local accounts are linked only on
  a verified email. An SSO user can never take the first (admin) account. New Google
  accounts stay inactive until an admin approves them, unless `OIDC_ALLOWED_DOMAINS` restricts who can sign in. Users who enrolled in TOTP are still asked
  for a code after Google sign-in; other identity providers are expected to enforce MFA themselves.
- **Sign-up requests**: anyone can ask for an account with a username and password. It is read-only and cannot sign in
  until an admin approves it; the waiting status is shown only after the right password. Five requests an hour per
  address and 200 waiting in total. The form has no email field because an unverified address could later be linked
  to its real owner's Google sign-in. `SIGNUP_ENABLED=false` turns it off.
- **API keys**: random 256-bit keys, stored as SHA-256 only, shown once, scoped (`score` or `scim`), optionally bound to one
  dataset, revocable, rate limited per key and audited on create/revoke.
- **SCIM**: bearer key with the `scim` scope only; cannot grant the admin role or deactivate the last active admin;
  deactivation bumps the token version so the user's sessions end at once; every change is audited with the key id.
- **E-filing data**: officer-entered filing fields (names, tax IDs, dates of birth) are stored in an encrypted column
  when `DATA_ENCRYPTION_KEYS` is set; CSV cells in FINGate packs are guarded against formula injection.
- **Four-eyes**: high-priority closures need a second, different reviewer; both steps are audited.
- **Shared rate limiting** across workers via the database.

## Update 2026-12-18 (third pass)

- **Field-level encryption**: Fernet (AES-128-CBC + HMAC-SHA256) for transaction narrations, source metadata
  and TOTP secrets; multiple keys for rotation; decrypt failures raise instead of returning garbage.
- **SAML**: XML parsed with entity resolution and network access off; signature verified against the configured
  certificate only; values read only from the signed element (signature-wrapping defence); issuer, audience,
  recipient, validity window, `InResponseTo` (bound to a signed RelayState) and one-time assertion IDs checked.
- **SSO hand-off tokens are single use.**
