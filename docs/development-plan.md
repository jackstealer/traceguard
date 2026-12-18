# TraceGuard Development Plan and Checklist

Status keys: `[x]` done and verified by tests or a browser run, `[~]` partial (see note), `[ ]` not done.

## Phase 0 — Inspection and planning
- [x] Repository inspected (empty), toolchain recorded
- [x] architecture.md, database-schema.md, detection-methodology.md, development-plan.md

## Phase 1 — Foundation
- [x] FastAPI app, env settings (secret required), JSON logging, consistent error format
- [x] SQLAlchemy models + Alembic migrations 0001 (foundation) and 0002 (analysis); migrations run in every test session
- [x] Auth: first-user-admin bootstrap, admin-only user creation, JWT, `/me`, role hierarchy
- [x] Health endpoint with DB check; frontend status indicator
- [x] React/Vite/Tailwind shell, 11-section sidebar, dark/light themes
- [x] Docker Compose (db, backend, frontend/nginx) verified serving on :8080

## Phase 2 — Dataset ingestion
- [x] CSV + Parquet upload, size cap, safe storage
- [x] Preview, automatic + manual mapping, AMLSim preset with label exclusion
- [x] Validation of IDs, timestamps, amounts, missing references, duplicates, currencies, statuses and self-transfers
- [x] Idempotent import (skip existing IDs, duplicate-file notice), validation report CSV
- [x] Account-attribute imports, dataset list/quality/delete with retention policy
- [x] Transaction Explorer with filters, sorting, pagination and provenance detail

## Phase 3 — Synthetic generator
- [x] Seeded deterministic generator, 6 pattern types + benign households, fingerprint
- [x] Ground truth in a separate table; AST test forbids detection from importing it

## Phase 4 — Graph engine
- [x] Cached build per dataset version; neighbourhoods, paths (time-ordering check), forward flow trace
- [x] Components, SCC, Louvain, degree, sampled betweenness, weekly snapshots, relationship timeline
- [x] Filters (date, amount, currency, channel, account type, status, alert status), 400-node cap

## Phase 5 — Graph UI
- [x] Cytoscape explorer: modes, filters, node/edge panels, expand, collapse, hide, search, path highlight, PNG export

## Phase 6 — Detection engine
- [x] 12 rule types, versioned DB rules, edit → new version, run snapshots
- [x] Full / date-range / account-group scopes, run comparison, immutable evidence with provenance

## Phase 7 — Scoring and anomaly detection
- [x] Four separate measures, versioned weights, component breakdown
- [x] Robust baselines (median/IQR), Isolation Forest (context only), model-version records
- [~] Supervised model is gradient boosting (scikit-learn), not LightGBM, and it runs in the Scenario Lab only. SHAP is not included; impurity-based feature importance is shown instead

## Phase 8 — Investigation management
- [x] Alert Center (filters, sort, statuses, structured feedback, grouping suggestions)
- [x] Investigations: workspace, notes with transaction refs and editing rules, conclusions (incl. inconclusive and disagreement), audit log

## Phase 9 — Transaction Story Replay
- [x] Account (+ onward trace) and investigation replays, play/pause, speed, slider, step, newly-activated nodes, running totals, record inspection, date/channel filters

## Phase 10 — Scenario Lab
- [x] Presets and custom configs, evaluation metrics, PR curves, P@K/R@K, coverage, missed patterns, method comparison, repeatability, ZIP export

## Phase 11 — Investigation Copilot
- [x] Intent routing, DB retrieval, citations, facts vs interpretation, missing info, decision guardrail
- [x] Optional LLM rephrasing with citation validation; retrieval mode by default

## Phase 12 — Final product features
- [x] Detection Quality monitor (per-rule stats, FP rate, review times, noisy rules, import quality, PSI drift)
- [x] Account Intelligence profile with historical comparison
- [x] PDF/CSV/JSON reports, versioned and hashed
- [x] Login/copilot rate limits, RBAC on all routes

## Phase 13 — Testing and hardening
- [x] Backend: 34 tests (unit, API, migrations, uploads, graph correctness, detection scenarios, ML evaluation repeatability), green on SQLite and PostgreSQL
- [x] Frontend: Vitest unit test; Playwright E2E suite (5 browser tests) with an isolated backend
- [x] Benchmarks at 6k / 30k / 120k transactions (README)
- [x] Security review (docs/security.md)

## Possible next steps
- Background job queue for imports and detection on datasets above ~150k transactions
- Neo4j adapter behind the graph-engine interface
- SHAP explanations and LightGBM for the supervised experiment
- httpOnly cookie sessions and a token revocation list for multi-user deployments
