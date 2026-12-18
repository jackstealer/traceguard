# TraceGuard Architecture

TraceGuard is a local-first investigation workbench for transaction networks. It ingests
transaction datasets, builds a time-aware directed graph, runs versioned and explainable
detection rules, and gives analysts a place to review, document and report on what the
rules surfaced. Every automated output is an analytical lead, never a conclusion.

## 1. Repository state at Phase 0

The working directory was empty (no code, no git repository). Everything here is new.
Toolchain found on the development machine: Python 3.13, Node 26, npm 11, Docker 29 with
Compose v5, Git 2.54. PostgreSQL is not installed natively and runs in Docker.

## 2. High-level components

```
 Browser (React + Vite SPA)
   |  REST/JSON over /api (Vite dev proxy or nginx in Docker)
   v
 FastAPI application  ----------------------------------------------+
   api/            thin HTTP layer: validation, auth, status codes    |
   services/       business logic (ingestion, graph, detection, ...)  |
   repositories/   query helpers reused by several services           |
   models/         SQLAlchemy ORM                                      |
   |                                                                   |
   v                                                                   |
 PostgreSQL 17 (system of record)      in-process graph cache (NetworkX) <+
```

* **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4, shadcn/ui-style components
  (copied into `src/components/ui`, as shadcn intends), Lucide icons, React Router,
  TanStack Query for server state, Zustand for small client state (theme, active dataset),
  Cytoscape.js for networks, Recharts for charts, Framer Motion for restrained motion.
* **Backend**: FastAPI, Pydantic v2, SQLAlchemy 2 (sync engine, psycopg 3 driver),
  Alembic migrations, Pandas + PyArrow for file parsing, NetworkX for graph analytics,
  scikit-learn for anomaly models.
* **Database**: PostgreSQL. Money is `NUMERIC(20,4)`; timestamps are `TIMESTAMPTZ` stored
  in UTC; flexible metadata is `JSONB` (JSON on SQLite in unit tests).

## 3. Key decisions

| Decision | Choice | Why |
|---|---|---|
| DB access | SQLAlchemy 2 sync sessions | Detection and graph work is CPU-bound pandas/NetworkX; async buys nothing and complicates it. FastAPI runs sync endpoints in a threadpool. |
| Graph store | NetworkX built from PostgreSQL, cached per dataset version | No extra server to run. Neo4j can be added later behind the same service interface. |
| Background jobs | FastAPI `BackgroundTasks` + job rows in the DB | Enough for demo-sized datasets. Redis/worker only if benchmarks show it is needed. |
| Auth | Username/password, bcrypt hashes, short-lived JWT bearer tokens | Local app, no external IdP needed. Roles: admin, investigator, reviewer, viewer. |
| Detection rules | Rule definitions stored as versioned rows; code implements a rule *type*, DB row holds parameters | Rules can be tuned in the UI without code changes, and each run snapshots the exact versions it used. |
| Ground truth | Separate `simulation_ground_truth` table, never read by detection code | Prevents label leakage; enforced by a test that inspects detection imports and queries. |
| Tests | pytest on SQLite by default, PostgreSQL when `TEST_DATABASE_URL` is set; Vitest; Playwright | Fast local loop, with the real database exercised in CI/Docker. |
| LLM copilot | Optional provider via env key; deterministic retrieval-only fallback | Core features never depend on an external API. |

## 4. Backend layout

```
backend/
  app/
    main.py                 app factory, routers, error handlers, request logging
    core/                   config, security (bcrypt/JWT), logging, db session, rate limiter
    api/                    auth, datasets, transactions, graph, simulator, detection (runs/rules/scoring/models),
                            alerts (+audit, users), investigations, insights (analytics, accounts, replay, copilot, reports)
    models/                 identity.py, data.py (datasets/entities/transactions), analysis.py (detection→reports)
    schemas/                Pydantic request models shared across routes (route-local ones live in the router)
    repositories/common.py  get-or-404, pagination helpers
    services/
      ingestion/            mapping, validation, files (safe storage/parsing), importer, workflow
      simulation/           generator (deterministic), service (import via the ingestion path)
      graph_engine/         engine (build, filters, queries, metrics, snapshots), cache
      detection/            catalog (v1 rules), rules (rule types + Isolation Forest), registry (versions), runner
      scoring/              scorer (four measures)
      evaluation/           metrics (the only reader of ground truth)
      investigation.py      alert workflow, grouping, investigations, notes, conclusions
      analytics.py          overview, quality monitor, drift, account profile
      copilot.py            retrieval, citations, guardrails, optional LLM
      reports.py            PDF/CSV/JSON
      datasets.py, audit.py, workflow_safety.py
  migrations/               Alembic 0001, 0002
  scripts/                  benchmark.py, e2e_server.py
  tests/                    34 pytest tests
```

Anomaly detection lives in `detection/rules.py` (`isolation_forest`) rather than in a separate
package, because it is just one more rule type that produces findings.

API routes stay thin: they parse input, check permissions and call a service.

## 5. Data flow

1. **Ingest**: upload file -> stored in a temp area -> preview + column mapping ->
   validation report -> confirm -> rows written in one DB transaction. Rejected rows are
   kept in the import job's report, never silently dropped. Re-importing an identical file
   is detected by content hash; transaction uniqueness is `(dataset_id, source_record_id)`.
2. **Graph**: built lazily from the dataset's transactions and entity relationships,
   cached in-process keyed by `(dataset_id, dataset.version)`. Importing data bumps the
   version, which invalidates the cache.
3. **Detect**: a run snapshots enabled rule versions and scoring weights, executes each
   rule over the graph/transactions, and writes alerts plus evidence rows that reference
   original transaction IDs.
4. **Investigate**: alerts are grouped into investigations; notes, feedback and status
   changes write audit events. Evidence rows are immutable.
5. **Evaluate**: for synthetic datasets, the evaluation service joins alerts to the
   separate ground-truth table after the run finishes.

## 6. Security and responsible use

* Secrets only from environment variables (`.env`, never committed).
* bcrypt password hashing, JWT with expiry, role checks per endpoint.
* Upload size limit, extension and content checks, pandas parsing with explicit dtypes,
  no `eval` of user content, ORM-parameterised SQL only.
* Audit events for imports, rule changes, alert status changes, feedback, notes,
  conclusions, report generation and deletions.
* The application never freezes accounts, moves money, files reports or labels people as
  criminals. UI and report text uses neutral language ("flagged for review").

## 7. Deployment

`docker compose up` starts `db` (PostgreSQL), `backend` (runs `alembic upgrade head`, then
uvicorn) and `frontend` (Vite build served by nginx, proxying `/api` to the backend).
For development, run PostgreSQL in Docker and the backend/frontend natively with reload.
