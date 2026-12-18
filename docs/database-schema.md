# TraceGuard Database Schema

PostgreSQL is the system of record. Conventions:

* Primary keys: `id` integer identity, except where a natural external ID matters (see below).
* Money: `NUMERIC(20,4)` + ISO 4217 `currency CHAR(3)`. Never floats.
* Time: `TIMESTAMPTZ` in UTC. The source timezone string, when known, is kept in
  `source_timezone`.
* Flexible attributes: `JSONB` (`metadata`, `parameters`, `details`).
* Every dataset-scoped table carries `dataset_id` with an index.
* Account, customer, device and merchant IDs from source files are stored as
  `external_id` (pseudonymous strings) and are unique per dataset.

Tables are introduced phase by phase through Alembic migrations. The status column
shows when each table lands.

## Identity and access

| Table | Key columns | Phase |
|---|---|---|
| `roles` | `name` unique (admin, investigator, reviewer, viewer), `description` | 1 |
| `users` | `username` unique, `email`, `password_hash`, `role_id` FK, `is_active`, `created_at` | 1 |
| `audit_events` | `user_id` FK null, `action`, `entity_type`, `entity_id`, `details` JSONB, `created_at` (indexed) | 1 |

## Datasets and ingestion

| Table | Key columns | Phase |
|---|---|---|
| `datasets` | `name`, `description`, `source_type` (upload/synthetic/amlsim), `status`, `version` (bumped on change), `content_hash`, `row_count`, `created_by`, `created_at`, `retention_days` | 1 |
| `dataset_import_jobs` | `dataset_id` FK, `file_name`, `file_hash`, `file_format`, `column_mapping` JSONB, `status`, `total_rows`, `accepted_rows`, `rejected_rows`, `report` JSONB (per-row errors, summary), `created_at`, `completed_at` | 1 |

## Entities

| Table | Key columns | Phase |
|---|---|---|
| `customers` | `dataset_id`, `external_id`, `customer_type`, `metadata`; unique (`dataset_id`,`external_id`) | 1 |
| `accounts` | `dataset_id`, `external_id`, `customer_id` FK null, `account_type`, `account_created_at`, `institution`, `country`, `currency`, `account_status`, `metadata`; unique (`dataset_id`,`external_id`) | 1 |
| `devices` | `dataset_id`, `external_id`, `device_type`, `metadata` | 1 |
| `merchants` | `dataset_id`, `external_id`, `name`, `category`, `metadata` | 1 |
| `entity_relationships` | `dataset_id`, `relationship_type` (OWNS, USES_DEVICE, ASSOCIATED_WITH, ...), `source_type`, `source_id`, `target_type`, `target_id`, `first_seen`, `last_seen`, `metadata` | 1 |

## Transactions

| Table | Key columns | Phase |
|---|---|---|
| `transactions` | `dataset_id`, `transaction_id` (source ID), `source_record_id`, `from_account_id` FK, `to_account_id` FK, `timestamp` TIMESTAMPTZ, `source_timezone`, `amount` NUMERIC(20,4), `currency`, `transaction_type`, `channel`, `status`, `device_id` FK null, `merchant_id` FK null, `reference`, `metadata` JSONB, `import_job_id` FK | 1 |

Indexes: `(dataset_id, timestamp)`, `(dataset_id, from_account_id, timestamp)`,
`(dataset_id, to_account_id, timestamp)`, unique `(dataset_id, transaction_id)`.

## Detection

| Table | Key columns | Phase |
|---|---|---|
| `detection_rules` | `rule_key` + `version` unique, `name`, `description`, `category`, `rule_type`, `parameters` JSONB, `severity` JSONB, `required_fields` JSONB, `explanation_template`, `enabled`, `is_current`, `created_by`, `created_at` | 6 |
| `scoring_configs` | `version`, `weights` JSONB, `is_current`, `created_at` | 7 |
| `detection_runs` | `dataset_id`, `dataset_version`, `status`, `scope` JSONB (full / date range / account / group), `rule_versions` JSONB snapshot, `scoring_version`, `model_versions` JSONB, `started_at`, `finished_at`, `stats` JSONB, `triggered_by` | 6 |
| `alerts` | `detection_run_id`, `dataset_id`, `title`, `category`, `priority`, `severity_score`, `evidence_score`, `completeness_score`, `priority_score`, `score_breakdown` JSONB, `triggered_rules` JSONB, `account_ids` JSONB, `status` (indexed), `assigned_to`, `created_at`, `updated_at` | 6 |
| `alert_evidence` | `alert_id`, `rule_key`, `rule_version`, `indicator`, `transaction_id` FK null, `account_id` FK null, `reason`, `details` JSONB, `provenance` JSONB, `created_at` — rows are never updated | 6 |
| `model_versions` | `name`, `version`, `model_type`, `training_dataset_id`, `feature_definitions` JSONB, `config` JSONB, `metrics` JSONB, `limitations`, `artifact_path`, `trained_at` | 7 |

## Investigation

| Table | Key columns | Phase |
|---|---|---|
| `investigations` | `title`, `dataset_id`, `status`, `priority`, `assigned_to`, `created_by`, `conclusion`, `conclusion_reasoning`, `concluded_by`, `concluded_at`, `created_at`, `updated_at` | 8 |
| `investigation_alerts` | `investigation_id`, `alert_id` unique pair | 8 |
| `investigation_notes` | `investigation_id`, `author_id`, `body`, `note_type` (note/observation), `transaction_refs` JSONB, `created_at`, `edited_at` | 8 |
| `analyst_feedback` | `alert_id`, `user_id`, `feedback` (potentially_relevant, not_enough_information, false_positive, requires_further_investigation, closed_after_review), `explanation`, `created_at` | 8 |
| `generated_reports` | `investigation_id`, `format`, `report_version`, `file_path`, `generated_by`, `created_at` | 12 |

## Simulation and evaluation

| Table | Key columns | Phase |
|---|---|---|
| `simulation_experiments` | `dataset_id`, `seed`, `config` JSONB, `generator_version`, `evaluation` JSONB, `created_at` | 3 |
| `simulation_ground_truth` | `experiment_id`, `pattern_id`, `pattern_type`, `entity_type`, `entity_external_id`, `is_suspicious_pattern`, `details` JSONB | 3 |

`simulation_ground_truth` is evaluation-only. Detection services must not import or query
it; a unit test enforces this.

## Retention and deletion policy

Deleting a dataset (admin only) removes, in one transaction: transactions, entities,
relationships, import jobs, detection runs, alerts and evidence, investigation links,
simulation experiments and ground truth for that dataset. Investigations that reference
the dataset are kept but marked `dataset_deleted`, with their notes and conclusions, so the
human record survives. An audit event records who deleted what and the row counts.
`datasets.retention_days` lets an admin purge datasets older than the configured period
via `POST /api/datasets/purge-expired`.
