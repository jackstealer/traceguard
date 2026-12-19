<div align="center">

<img src="docs/assets/banner.svg" alt="TraceGuard: follow the money, reveal the network" width="100%">

<br>

**A local-first financial-crime investigation workbench.**<br>
Import transactions, build a time-aware money graph, run explainable detection rules, and take
analysts from the first alert to a regulator-ready filing.

<br>

![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?style=for-the-badge&logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-eab308?style=for-the-badge)](LICENSE)

![Tests](https://img.shields.io/badge/backend_tests-66_passing-22c55e?style=flat-square)
![Detection rules](https://img.shields.io/badge/detection_rules-12-a78bfa?style=flat-square)
![SSO](https://img.shields.io/badge/SSO-OIDC_%7C_SAML_2.0-0ea5e9?style=flat-square)
![SCIM](https://img.shields.io/badge/provisioning-SCIM_2.0-0ea5e9?style=flat-square)
![Filings](https://img.shields.io/badge/filings-FinCEN_SAR_%7C_FIU--IND_STR-f59e0b?style=flat-square)

<br>

<a href="https://13-236-223-90.sslip.io"><img src="https://img.shields.io/badge/%E2%96%B6%20Live%20demo-13--236--223--90.sslip.io-7c3aed?style=for-the-badge" alt="Live demo"></a>

<sub>Sign-in required: an administrator approves every account.</sub>

<br><br>

[**Live demo**](https://13-236-223-90.sslip.io) ·
[**Screenshots**](#-screenshots) ·
[**Quick start**](#-quick-start) ·
[**Features**](#-features) ·
[**Architecture**](#-architecture) ·
[**How detection works**](#-how-detection-works) ·
[**Deploy**](#-deployment) ·
[**Docs**](#-documentation)

</div>

<br>

> [!IMPORTANT]
> **Responsible use.** Every alert is an analytical lead that needs contextual human review, not a
> finding of wrongdoing. TraceGuard never freezes accounts, moves money, submits reports or labels
> people as criminals. It does not claim regulatory certification. Use it only with synthetic data or
> data you are authorised to analyse.

<br>

## ✨ Why TraceGuard

<table>
<tr>
<td width="33%" valign="top">

### 🕸️ See the network
Money laundering hides in relationships, not single rows. TraceGuard turns transactions into a
**time-aware graph**: fan-in, fan-out, layering chains, cycles and pass-through accounts stand out
at a glance.

</td>
<td width="33%" valign="top">

### 🔍 Explain every alert
Every alert answers **"Why was this flagged?"**: the indicators that fired, the exact transactions
behind them, how much each one contributed, what is missing and what innocent explanations remain.

</td>
<td width="33%" valign="top">

### 📑 Finish the case
Investigations, notes, four-eyes approval, animated money replay and hashed PDF reports, all the way
to **FinCEN SAR XML** and **FIU-IND FINGate** files ready for a compliance officer to upload.

</td>
</tr>
</table>

<br>

## 📸 Screenshots

<img src="docs/assets/screenshots/overview.png" alt="Overview dashboard" width="100%">
<p align="center"><sub><b>Overview</b>: volumes, flows, alert trends and data quality at a glance</sub></p>

<table>
<tr>
<td width="50%" valign="top" align="center"><img src="docs/assets/screenshots/network.png" alt="Network Intelligence: the money graph" width="100%"><br><sub><b>Network Intelligence: the money graph</b></sub></td>
<td width="50%" valign="top" align="center"><img src="docs/assets/screenshots/replay.png" alt="Transaction Replay: money moving in time order" width="100%"><br><sub><b>Transaction Replay: money moving in time order</b></sub></td>
</tr>
<tr>
<td width="50%" valign="top" align="center"><img src="docs/assets/screenshots/alert-explained.png" alt="Alert Center: why was this flagged?" width="100%"><br><sub><b>Alert Center: why was this flagged?</b></sub></td>
<td width="50%" valign="top" align="center"><img src="docs/assets/screenshots/investigation.png" alt="Investigation workspace: graph, filings and human conclusion" width="100%"><br><sub><b>Investigation workspace: graph, filings and human conclusion</b></sub></td>
</tr>
</table>

<img src="docs/assets/screenshots/scenario-lab.png" alt="Scenario Lab evaluation" width="100%">
<p align="center"><sub><b>Scenario Lab</b>: precision, recall and the confusion matrix on synthetic data</sub></p>

<sub>All screenshots use the built-in synthetic generator: no real people or accounts. Regenerate with <code>npx playwright test -c playwright.shots.config.ts</code> in <code>frontend/</code>.</sub>

<br>

## 🚀 Quick start

> **Requirements:** Docker Desktop (or Docker Engine with Compose v2) and about 3 GB of free RAM.

```bash
git clone https://github.com/jackstealer/traceguard.git && cd traceguard
cp .env.example .env
# Set POSTGRES_PASSWORD and JWT_SECRET (48+ random characters):
python -c "import secrets; print(secrets.token_urlsafe(48))"
docker compose up -d --build
```

Open **<http://localhost:8080>**. The first account you create becomes the administrator.

<details open>
<summary><b>🎯 A five-minute tour</b></summary>

<br>

| Step | Where | What to do |
|:---:|---|---|
| 1 | **Scenario Lab** | Generate the `small` preset, then click **Run detection + evaluate** |
| 2 | **Alert Center** | Open an alert, read *Why was this flagged?*, and give feedback |
| 3 | **Investigations** | Select alerts, choose **Create investigation**, add notes and a conclusion |
| 4 | **Transaction Replay** | Watch the money move, account by account, in time order |
| 5 | **Reports** | Export a hashed PDF, or a FinCEN SAR / FIU-IND STR filing pack |

API docs are at <http://localhost:8080/api/docs> (turned off when `ENVIRONMENT=production`).

</details>

<br>

## 🧩 Features

<table>
<tr>
<td width="50%" valign="top">

#### 📥 Ingestion
CSV and Parquet upload with preview, automatic and manual column mapping and an AMLSim preset (its
label columns are excluded). Row-level validation with a downloadable report, idempotent re-imports,
UTC storage with source-timezone handling, `NUMERIC` money.

#### 🧪 Synthetic lab
A seeded, deterministic generator (salaries, purchases, P2P, bills) with injected fan-in, fan-out,
chains, cycles, pass-through and dormant-reactivation patterns, plus benign shared-device households.
Labels live in a separate, evaluation-only table.

#### 🕸️ Graph engine
NetworkX graph cached per dataset version: neighbourhoods, time-ordered paths, forward money
tracing, components, SCCs, Louvain communities, degree and sampled betweenness, weekly snapshots and
relationship timelines.

#### 🎯 Detection & scoring
12 rule types stored as **versioned database rows** (9 core indicators, 3 context-only signals).
Each run snapshots the exact rule versions, parameters and weights. Four separate scores: severity,
evidence strength, data completeness and investigation priority.

#### 🧠 Copilot
Retrieval-grounded answers where every fact cites a transaction, evidence row or alert. Optional LLM
rephrasing is rejected if it cites anything that was not retrieved. It refuses block, report or guilt
decisions.

</td>
<td width="50%" valign="top">

#### 🗂️ Casework
Alert statuses and structured feedback, overlap-based grouping, investigations with notes and a
conclusion (inconclusive, or disagreeing with the algorithm, included), bulk triage, SLA deadlines
with overdue tracking and four-eyes approval for closing high-priority alerts.

#### ▶️ Replay
Chronological, animated money-flow replay for an account (with onward tracing) or a whole
investigation, with playback speed, a timeline slider and record inspection.

#### 📊 Scenario Lab & monitoring
Precision, recall, F1, PR-AUC, P@K / R@K, confusion matrix and pattern coverage, comparing rules,
Isolation Forest and a supervised model. Noisy-rule flags, review times, import quality and PSI drift.

#### 📑 Reports & e-filing
PDF (with a network drawing), formula-injection-safe CSV and JSON exports, versioned, SHA-256 hashed
and audited. FinCEN SAR batch XML validated against FinCEN's schema, acknowledgement import, and an
FIU-IND FINGate 2.0 STR pack.

#### 🛡️ Enterprise & security
Teams with dataset-level access, **account sign-up and Google sign-in, both with admin approval**, **OIDC and SAML 2.0** sign-on, **SCIM 2.0** provisioning (tested
live with Okta), TOTP two-factor, lockout, field-level encryption, retention purge, append-only audit
log, Prometheus metrics, watchlist screening and a real-time scoring API with scoped keys.

</td>
</tr>
</table>

<br>

## 🏗️ Architecture

```mermaid
flowchart LR
    U([👤 Analyst]) -->|HTTPS| N[nginx<br/>SPA + security headers]
    N -->|/api| A[FastAPI<br/>REST · SCIM · SSO]
    A --> S[Services<br/>ingestion · detection · scoring<br/>copilot · reports · e-filing]
    S --> G[(Graph cache<br/>NetworkX)]
    S --> P[(PostgreSQL 17<br/>versioned rules · evidence · audit)]
    IdP[🔐 Google / Okta / Entra ID] -. OIDC · SAML · SCIM .-> A
    Ext[🏦 Core banking] -. scoring API .-> A
    P -. dump every 6 h on AWS .-> B[(S3 backups)]
    S -. SAR XML · FINGate pack .-> CO([📤 Compliance officer])
```

<table>
<tr><th align="left">Layer</th><th align="left">Stack</th></tr>
<tr><td>Frontend</td><td>React 19 · TypeScript · Vite · Tailwind CSS 4 · TanStack Query · Cytoscape.js · Recharts</td></tr>
<tr><td>Backend</td><td>Python 3.13 · FastAPI · SQLAlchemy · Alembic · pandas · NetworkX · scikit-learn · lxml</td></tr>
<tr><td>Data</td><td>PostgreSQL 17, in Docker or on Amazon RDS (SQLite for the fast test run)</td></tr>
<tr><td>Ops</td><td>Docker Compose · nginx · nightly backups, copied to S3 every 6 hours on AWS · Prometheus metrics · AWS deployment scripts</td></tr>
</table>

<br>

## 🔬 How detection works

```mermaid
flowchart LR
    I[📥 Import<br/>validate · map · dedupe] --> GR[🕸️ Build graph<br/>per dataset version]
    GR --> R[🎯 Run rules<br/>snapshot versions + weights]
    R --> E[🧾 Evidence<br/>immutable, with provenance]
    E --> SC[⚖️ Score<br/>severity · evidence · completeness · priority]
    SC --> AL[🚨 Alert<br/>+ Why was this flagged?]
    AL --> H{👤 Human review}
    H -->|feedback| R
    H --> INV[🗂️ Investigation → report → filing]
```

Rule thresholds are explicit, versioned and editable. Feedback flows back into monitoring, so noisy
rules show up in the numbers instead of in analysts' inboxes. The full method is in
[`docs/detection-methodology.md`](docs/detection-methodology.md).

<br>

## ⚡ Measured performance

Windows 11 laptop, PostgreSQL 17 in Docker, `backend/scripts/benchmark.py` with seed 7:

| Preset | Transactions | Accounts | Generate + import | Graph load | Detection | Precision / Recall* |
|---|---:|---:|---:|---:|---:|:---:|
| small | 6,123 | 363 | 12.1 s | 1.0 s | 5.7 s | 0.984 / 0.969 |
| medium | 30,248 | 1,623 | 29.2 s | 6.8 s | 21.9 s | 0.992 / 0.992 |
| large | 120,458 | 5,258 | 130.3 s | 20.5 s | 47.6 s | 0.960 / 0.989 |

<sub>* On synthetic data. These figures say nothing about real-world effectiveness. About 120k
transactions is the largest size claimed; beyond that, move imports and detection to a job queue.</sub>

<br>

## 🛠️ Local development

<details>
<summary><b>Backend</b> (Python 3.12+, developed on 3.13)</summary>

```bash
docker compose up -d db          # database only
cd backend
python -m venv .venv
.venv/Scripts/activate           # Windows; macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp ../.env.example .env          # set DATABASE_URL (localhost) and JWT_SECRET
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

</details>

<details>
<summary><b>Frontend</b> (Node 22+, developed on Node 26)</summary>

```bash
cd frontend
npm ci
npm run dev                      # http://localhost:5173, proxies /api to :8000
```

</details>

<details>
<summary><b>Tests</b></summary>

```bash
cd backend && python -m pytest -q          # 66 tests on SQLite
TEST_DATABASE_URL=postgresql+psycopg://.../traceguard_test python -m pytest -q   # same suite on PostgreSQL
cd frontend && npm test                    # Vitest unit tests
cd frontend && npx playwright test         # browser end-to-end tests
```

The suite runs the Alembic migrations, then covers the core scenarios: a clean dataset produces no
alerts, synthetic patterns are found with transaction-level evidence, shared devices stay context
only, malformed uploads are reported, replay matches the database, feedback and audit work while
evidence stays unchanged, and the same seed reproduces the same results. It also covers label-leakage
guards, RBAC, rate limiting, SSO, SCIM, e-filing and the copilot's citation guardrails.

</details>

<br>

## ☁️ Deployment

| Target | How | Notes |
|---|---|---|
| 🐳 **Any Docker host** | `docker compose up -d --build` | Put a TLS reverse proxy in front. See [deployment guide](docs/deployment.md) |
| ☁️ **AWS** | `bash deploy/aws/deploy.sh` | One EC2 instance behind CloudFront HTTPS, SSM access only, secrets in Parameter Store, backups to S3 |
| 🔒 **AWS without CloudFront** | Caddy on the instance | Free Let's Encrypt HTTPS on `<ip>.sslip.io` for accounts not yet cleared for CloudFront. See the [guide](docs/deployment.md) |
| 🗄️ **Managed database** | `docker-compose.rds.yml` | Amazon RDS in place of the `db` container, over verified TLS. You create the instance; see the [guide](docs/deployment.md#managed-database-amazon-rds) |

In production, set `ENVIRONMENT=production`, a long random `JWT_SECRET`, `DATA_ENCRYPTION_KEYS` for
field-level encryption, and create the admin account before the site is reachable.

**The live site** runs the app on one EC2 server behind Caddy, with its data in a private, encrypted RDS PostgreSQL 17
instance that only that server can reach.

**Google sign-in** needs your own Google OAuth client: set `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and
`OIDC_REDIRECT_URI` in `.env`. The button stays hidden until then. New accounts wait for an administrator's approval
unless `OIDC_ALLOWED_DOMAINS` is set.

**Backups**

| Copy | How often | Kept |
|---|---|---|
| `backups` volume on the server | every 24 hours | 14 days |
| Private S3 bucket (AWS): database and uploaded files | every 6 hours | 35 days |

The server can add S3 backups but cannot read or delete them. `DATA_ENCRYPTION_KEYS` is not in any backup: store it
separately, because encrypted fields cannot be read without it. Restore steps are in the
[deployment guide](docs/deployment.md#5-backups-and-restore).

<br>

## 📂 Repository layout

```text
traceguard/
├── backend/            FastAPI app
│   ├── app/api/        routes (auth, alerts, graph, SCIM, SSO, filings…)
│   ├── app/services/   detection, scoring, graph engine, copilot, reports, e-filing
│   ├── app/models/     SQLAlchemy ORM
│   ├── migrations/     Alembic
│   └── tests/          pytest suite
├── frontend/           React + TypeScript + Vite + Tailwind
│   ├── src/pages/      Overview, Alerts, Network, Replay, Scenario Lab, Reports…
│   ├── src/graph/      Cytoscape network views
│   └── e2e/            Playwright
├── deploy/aws/         one-command AWS deployment and teardown
├── docs/               architecture, methodology, API, security, user guide
├── docker-compose.yml
└── docker-compose.rds.yml   override for a managed PostgreSQL (Amazon RDS)
```

<br>

## 📚 Documentation

<table>
<tr>
<td valign="top">

**Understand it**
- [Architecture](docs/architecture.md)
- [Detection methodology](docs/detection-methodology.md)
- [Database schema & retention](docs/database-schema.md)

</td>
<td valign="top">

**Use it**
- [User guide](docs/user-guide.md)
- [API reference](docs/api-documentation.md)
- [Privacy & data protection](docs/privacy-and-data-protection.md)

</td>
<td valign="top">

**Run it**
- [Production deployment](docs/deployment.md)
- [Security review](docs/security.md)
- [Production-readiness audit](docs/production-readiness-audit.md)

</td>
</tr>
</table>

<br>

## ⚠️ Known limitations

- Rule thresholds are illustrative defaults, not calibrated on real banking data. The synthetic
  generator encodes the same assumptions, so synthetic scores are optimistic.
- The supervised experiment leans on `active_days`, because synthetic pattern accounts are newly
  opened. This generator artefact is shown openly in the feature-importance chart.
- Amounts are never converted between currencies; multi-currency figures are reported per currency.
- Each API worker keeps its own graph cache, so memory grows with `WEB_CONCURRENCY`. Rate limits,
  lockouts and detection-run claims are shared through the database.
- Runs on one app server. Uploaded files are on that server's disk, so adding a second server needs shared
  storage and a load balancer first. Nothing sends an alert if a backup fails.
- E-filing files are produced for a compliance officer to upload. TraceGuard does not submit to
  regulators. Check FINGate headers against your FIU-IND template on first use.
- The copilot runs in retrieval mode unless `LLM_API_KEY` and `LLM_MODEL` are set. With an LLM it
  only rephrases retrieved facts.

<br>

## 📄 License

Released under the [MIT License](LICENSE).

<br>

<div align="center">

<sub>Built for analysts who need to <b>show their work</b>. Every alert explained, every decision audited.</sub>

<br><br>

⭐ **If TraceGuard helps you, star the repo.**

</div>
