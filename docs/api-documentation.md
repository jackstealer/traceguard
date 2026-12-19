# TraceGuard API

Generated from the FastAPI OpenAPI schema. Interactive docs (off when ENVIRONMENT=production): http://localhost:8080/api/docs (Swagger UI).

All endpoints except /api/health, /api/auth/login, /api/auth/bootstrap-status and first-run /api/auth/register and /api/auth/signup require Authorization: Bearer <token>.
Errors use one shape: {"error": {"code": "...", "message": "...", "details": ...}}. Lists are paginated with page and page_size (max 500).

Roles (each includes the ones below): admin > investigator > reviewer > viewer.

## health

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/health | Health |  |

## auth

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/auth/bootstrap-status | Bootstrap Status. Tells the login page whether the first (admin) account still needs creating. |  |
| POST | /api/auth/register | Register. The very first account becomes admin. After that only admins can create users. | body: RegisterRequest |
| POST | /api/auth/login | Login | body: LoginRequest |
| GET | /api/auth/me | Me |  |

## datasets

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/datasets/schema | Canonical Schema |  |
| GET | /api/datasets | List Datasets |  |
| POST | /api/datasets | Create Dataset | body: DatasetCreate |
| GET | /api/datasets/{dataset_id} | Get Dataset | dataset_id |
| DELETE | /api/datasets/{dataset_id} | Delete Dataset | dataset_id |
| GET | /api/datasets/{dataset_id}/quality | Dataset Quality | dataset_id |
| POST | /api/datasets/purge-expired | Purge Expired |  |
| POST | /api/datasets/{dataset_id}/uploads | Upload | dataset_id, body: Body_upload_api_datasets__dataset_id__uploads_post |
| POST | /api/datasets/{dataset_id}/imports/{job_id}/validate | Validate | dataset_id, job_id, body: ValidateRequest |
| POST | /api/datasets/{dataset_id}/imports/{job_id}/confirm | Confirm | dataset_id, job_id |
| GET | /api/datasets/{dataset_id}/imports/{job_id}/report.csv | Import Report | dataset_id, job_id |

## transactions

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/transactions | List Transactions | dataset_id, account, date_from, date_to, min_amount, max_amount, currency, channel, status, q, sort, page, page_size |
| GET | /api/transactions/{tx_pk} | Get Transaction | tx_pk |

## graph

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/graph/network | Network | dataset_id, limit, alert_status, include_devices, date_from, date_to, min_amount, max_amount, currency, channel, account_type, status |
| GET | /api/graph/neighborhood/{account} | Neighborhood | account, dataset_id, hops, limit, include_devices, date_from, date_to, min_amount, max_amount, currency, channel, account_type, status |
| GET | /api/graph/paths | Paths | dataset_id, source, target, max_hops, date_from, date_to, min_amount, max_amount, currency, channel, account_type, status |
| GET | /api/graph/flow/{account} | Flow | account, dataset_id, hops, window_hours, date_from, date_to, min_amount, max_amount, currency, channel, account_type, status |
| GET | /api/graph/metrics | Metrics | dataset_id |
| GET | /api/graph/snapshots | Snapshots | dataset_id, freq |
| GET | /api/graph/timeline/{account} | Relationship Timeline | account, dataset_id |

## simulator

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/simulator/presets | Presets |  |
| POST | /api/simulator/generate | Generate | body: GenerateRequest |
| GET | /api/simulator/experiments | Experiments |  |
| GET | /api/simulator/experiments/{exp_id} | Experiment | exp_id |
| POST | /api/simulator/evaluate | Evaluate | body: EvaluateRequest |
| GET | /api/simulator/experiments/{exp_id}/export | Export. Zip of the generated transactions, accounts and (separately) the evaluation labels. | exp_id |

## detection

| Method | Path | Summary | Parameters |
|---|---|---|---|
| POST | /api/detection/run | Run | body: RunRequest |
| GET | /api/detection/runs | Runs | dataset_id |
| GET | /api/detection/runs/compare | Compare | a, b |
| GET | /api/detection/runs/{run_id} | Get Run | run_id |
| GET | /api/rules | Rules |  |
| GET | /api/rules/{rule_key}/history | Rule History | rule_key |
| PUT | /api/rules/{rule_key} | Update Rule | rule_key, body: RuleUpdate |
| GET | /api/scoring | Scoring |  |
| PUT | /api/scoring | Update Scoring | body: ScoringUpdate |
| GET | /api/models | Models |  |

## alerts

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/alerts | List Alerts | dataset_id, status, priority, category, account, run_id, assigned_to, min_completeness, max_completeness, date_from, date_to, q, open_only, sort, page, page_size |
| GET | /api/alerts/groups | Alert Groups | dataset_id, run_id |
| GET | /api/alerts/{alert_id} | Get Alert | alert_id |
| PATCH | /api/alerts/{alert_id} | Patch Alert | alert_id, body: AlertPatch |
| POST | /api/alerts/{alert_id}/feedback | Feedback | alert_id, body: FeedbackIn |
| GET | /api/audit | Audit Log | entity_type, entity_id, action, page, page_size |
| GET | /api/users | Users |  |

## investigations

| Method | Path | Summary | Parameters |
|---|---|---|---|
| POST | /api/investigations | Create | body: InvestigationIn |
| GET | /api/investigations | List Investigations | status, dataset_id |
| GET | /api/investigations/{inv_id} | Get | inv_id |
| PATCH | /api/investigations/{inv_id} | Patch | inv_id, body: InvestigationPatch |
| POST | /api/investigations/{inv_id}/alerts | Add Alerts | inv_id, body: AlertIds |
| POST | /api/investigations/{inv_id}/notes | Add Note | inv_id, body: NoteIn |
| PATCH | /api/investigations/{inv_id}/notes/{note_id} | Edit Note | inv_id, note_id, body: NoteIn |
| GET | /api/investigations/{inv_id}/graph | Graph | inv_id, include_devices |

## insights

| Method | Path | Summary | Parameters |
|---|---|---|---|
| GET | /api/analytics/overview | Overview | dataset_id |
| GET | /api/analytics/quality-monitor | Quality Monitor | dataset_id |
| GET | /api/accounts | Accounts | dataset_id, q, page, page_size |
| GET | /api/accounts/{account_id}/profile | Profile | account_id |
| GET | /api/accounts/lookup | Lookup | dataset_id, external_id |
| GET | /api/replay | Replay. Chronological transaction events for an account (its own transactions plus money traced | dataset_id, account, investigation_id, hops, window_hours, date_from, date_to, channel, limit |
| POST | /api/copilot/query | Copilot Query | body: CopilotIn |
| POST | /api/reports/generate | Generate Report | body: ReportIn |
| GET | /api/reports | List Reports | investigation_id |
| GET | /api/reports/{report_id} | Download Report | report_id |
