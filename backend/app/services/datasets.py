"""Dataset summaries, data-quality statistics, deletion and retention."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.orm import Session

from app.models import (
    Account, Alert, Dataset, DatasetImportJob, DetectionRun, Investigation, SimulationExperiment, Transaction, User,
)
from app.repositories.common import iso
from app.services import audit
from app.services.graph_engine.cache import invalidate


def dataset_out(db: Session, d: Dataset) -> dict:
    accounts = db.scalar(select(func.count(Account.id)).where(Account.dataset_id == d.id))
    tmin, tmax = db.execute(select(func.min(Transaction.timestamp), func.max(Transaction.timestamp))
                            .where(Transaction.dataset_id == d.id)).one()
    experiment = db.scalar(select(SimulationExperiment.id).where(SimulationExperiment.dataset_id == d.id))
    return {"id": d.id, "name": d.name, "description": d.description, "source_type": d.source_type,
            "status": d.status, "version": d.version, "transaction_count": d.row_count,
            "account_count": accounts, "first_transaction": iso(tmin), "last_transaction": iso(tmax),
            "retention_days": d.retention_days, "auto_detect": bool(d.auto_detect), "team_id": d.team_id, "created_at": iso(d.created_at),
            "simulation_experiment_id": experiment}


def quality(db: Session, d: Dataset) -> dict:
    T = Transaction
    total = d.row_count or 0
    filled = lambda col: func.sum(case((col.is_not(None), 1), else_=0))  # noqa: E731
    row = db.execute(select(
        filled(T.channel), filled(T.transaction_type), filled(T.device_id), filled(T.reference),
    ).where(T.dataset_id == d.id)).one()
    completeness = {name: round(100 * (v or 0) / total, 1) if total else 0.0
                    for name, v in zip(["channel", "transaction_type", "device_id", "reference"], row)}

    acc_total = db.scalar(select(func.count(Account.id)).where(Account.dataset_id == d.id)) or 0
    acc_row = db.execute(select(filled(Account.account_type), filled(Account.account_created_at),
                                filled(Account.customer_id), filled(Account.country))
                         .where(Account.dataset_id == d.id)).one()
    account_completeness = {name: round(100 * (v or 0) / acc_total, 1) if acc_total else 0.0
                            for name, v in zip(["account_type", "account_created_at", "customer_id", "country"], acc_row)}

    dist = lambda col: dict(db.execute(select(col, func.count()).where(T.dataset_id == d.id).group_by(col)).all())  # noqa: E731
    jobs = db.scalars(select(DatasetImportJob).where(DatasetImportJob.dataset_id == d.id)
                      .order_by(DatasetImportJob.id)).all()
    total_rows = sum(j.total_rows for j in jobs if j.status in ("validated", "imported"))
    rejected = sum(j.rejected_rows for j in jobs if j.status in ("validated", "imported"))
    error_counts: dict[str, int] = {}
    for j in jobs:
        for code, n in j.report.get("summary", {}).get("error_counts", {}).items():
            error_counts[code] = error_counts.get(code, 0) + n

    issues = []
    if total == 0:
        issues.append("Dataset has no transactions.")
    if acc_total and account_completeness["account_type"] < 50:
        issues.append("Most accounts have no account type; type-based rule exclusions cannot apply.")
    if total and completeness["channel"] < 50:
        issues.append("Most transactions have no channel.")
    if rejected:
        issues.append(f"{rejected} source rows were rejected during import (see import reports).")
    status_ok = total > 0 and (rejected / total_rows if total_rows else 0) < 0.05
    return {
        "dataset_id": d.id, "transaction_count": total, "account_count": acc_total,
        "status": "good" if status_ok and not issues[1:] else ("attention" if total else "empty"),
        "field_completeness": completeness, "account_field_completeness": account_completeness,
        "status_distribution": {k or "unknown": v for k, v in dist(T.status).items()},
        "currency_distribution": {k: v for k, v in dist(T.currency).items()},
        "channel_distribution": {k or "unknown": v for k, v in dist(T.channel).items()},
        "import_rows_total": total_rows, "import_rows_rejected": rejected,
        "rejection_error_counts": error_counts, "issues": issues,
        "imports": [{"job_id": j.id, "file_name": j.file_name, "kind": j.column_mapping.get("kind"),
                     "status": j.status, "total_rows": j.total_rows, "accepted_rows": j.accepted_rows,
                     "rejected_rows": j.rejected_rows, "created_at": iso(j.created_at),
                     "outcome": j.report.get("outcome")} for j in jobs],
    }


def delete_dataset(db: Session, d: Dataset, user: User | None) -> dict:
    """Retention policy (docs/database-schema.md): data and automated results go; human
    investigation records stay, flagged dataset_deleted."""
    counts = {
        "transactions": d.row_count,
        "alerts": db.scalar(select(func.count(Alert.id)).where(Alert.dataset_id == d.id)),
        "detection_runs": db.scalar(select(func.count(DetectionRun.id)).where(DetectionRun.dataset_id == d.id)),
    }
    db.execute(update(Investigation).where(Investigation.dataset_id == d.id)
               .values(dataset_deleted=True, dataset_id=None))
    db.execute(delete(Dataset).where(Dataset.id == d.id))
    audit.record(db, user, "dataset.deleted", "dataset", d.id, name=d.name, **counts)
    db.commit()
    invalidate(d.id)
    return counts


def purge_expired(db: Session, user: User | None) -> list[int]:
    now = datetime.now(UTC)
    purged = []
    for d in db.scalars(select(Dataset).where(Dataset.retention_days.is_not(None))).all():
        created = d.created_at if d.created_at.tzinfo else d.created_at.replace(tzinfo=UTC)
        if created + timedelta(days=d.retention_days) < now:
            delete_dataset(db, d, user)
            purged.append(d.id)
    return purged


def scheduled_purge() -> list[int]:
    """Retention purge run by the server itself. With several workers or replicas only the one holding
    the Postgres advisory lock does the work; the others skip this round."""
    from sqlalchemy import text
    from app.core.db import SessionLocal, engine
    with engine.connect() as lock_conn:
        if engine.dialect.name == "postgresql":
            if not lock_conn.execute(text("SELECT pg_try_advisory_lock(7312)")).scalar():
                return []
        try:
            with SessionLocal() as db:
                return purge_expired(db, None)
        finally:
            if engine.dialect.name == "postgresql":
                lock_conn.execute(text("SELECT pg_advisory_unlock(7312)"))
