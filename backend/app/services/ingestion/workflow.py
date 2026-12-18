"""Upload -> preview -> validate -> confirm, recorded on a DatasetImportJob."""
import csv
import io
from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Dataset, DatasetImportJob, User
from app.services import audit
from app.services.ingestion import importer
from app.services.ingestion.files import iter_frames, read_frame, stored_path
from app.services.ingestion.mapping import detect_preset, suggest_mapping
from app.services.ingestion.validation import validate_accounts, validate_transactions
from app.services.workflow_safety import safe_cell

MAX_STORED_ERRORS = 5000


def create_job(db: Session, dataset: Dataset, user: User, file_name: str, sha: str, fmt: str, kind: str) -> dict:
    df = read_frame(stored_path(sha, fmt), fmt, nrows=50)
    columns = list(df.columns)
    previous = db.scalar(select(DatasetImportJob).where(
        DatasetImportJob.dataset_id == dataset.id, DatasetImportJob.file_hash == sha,
        DatasetImportJob.status == "imported"))
    job = DatasetImportJob(dataset_id=dataset.id, file_name=file_name[:255], file_hash=sha, file_format=fmt,
                           status="uploaded", created_by=user.id,
                           column_mapping={"kind": kind, "mapping": suggest_mapping(columns, kind)})
    db.add(job)
    db.flush()
    audit.record(db, user, "dataset.file_uploaded", "dataset", dataset.id, job_id=job.id, file=file_name, sha256=sha)
    db.commit()
    return {
        "job_id": job.id, "kind": kind, "columns": columns,
        "preview": df.head(20).to_dict("records"),
        "suggested_mapping": job.column_mapping["mapping"],
        "detected_preset": detect_preset(columns) if kind == "transactions" else None,
        "already_imported_job_id": previous.id if previous else None,
    }


def _chunks(job: DatasetImportJob, options: dict):
    """Validate the stored file chunk by chunk. Yields one ValidationResult per chunk; row numbers
    and duplicate detection span the whole file."""
    seen: set[str] = set()
    offset = 0
    tz = options.get("source_timezone", "UTC")
    for df in iter_frames(stored_path(job.file_hash, job.file_format), job.file_format):
        if options["kind"] == "accounts":
            r = validate_accounts(df, options["mapping"], source_timezone=tz, row_offset=offset, seen_ids=seen)
        else:
            r = validate_transactions(df, options["mapping"], default_currency=options.get("default_currency", "INR"),
                                      source_timezone=tz, row_offset=offset, seen_ids=seen)
        offset += len(df)
        yield r


def _summarise(results) -> tuple[dict, list[dict], int]:
    """Fold per-chunk results into one summary without keeping the records in memory."""
    total = valid = rejected = 0
    counts: Counter = Counter()
    errors: list[dict] = []
    n_errors = 0
    warnings: list[str] = []
    excluded: list[str] = []
    for r in results:
        s = r.summary()
        total += s["total_rows"]
        valid += s["valid_rows"]
        rejected += s["rejected_rows"]
        counts.update(s["error_counts"])
        n_errors += len(r.errors)
        if len(errors) < MAX_STORED_ERRORS:
            errors.extend(r.errors[:MAX_STORED_ERRORS - len(errors)])
        warnings.extend(w for w in r.warnings if w not in warnings)
        excluded = excluded or r.excluded_columns
    summary = {"total_rows": total, "valid_rows": valid, "rejected_rows": rejected, "error_counts": dict(counts),
               "warnings": warnings, "excluded_label_columns": excluded}
    return summary, errors, n_errors


def validate_job(db: Session, job: DatasetImportJob, user: User, mapping: dict, default_currency: str,
                 source_timezone: str) -> dict:
    if job.status == "imported":
        raise ValueError("This import job has already been imported")
    options = {"kind": job.column_mapping.get("kind", "transactions"), "mapping": mapping,
               "default_currency": default_currency, "source_timezone": source_timezone}
    summary, errors, n_errors = _summarise(_chunks(job, options))
    job.column_mapping = options
    job.total_rows = summary["total_rows"]
    job.accepted_rows = summary["valid_rows"]
    job.rejected_rows = summary["rejected_rows"]
    job.report = {"summary": summary, "errors": errors, "errors_truncated": n_errors > MAX_STORED_ERRORS}
    job.status = "validated"
    audit.record(db, user, "dataset.file_validated", "dataset", job.dataset_id, job_id=job.id,
                 valid_rows=summary["valid_rows"], rejected_rows=summary["rejected_rows"])
    db.commit()
    return {"job_id": job.id, **summary, "sample_errors": errors[:100]}


def confirm_job(db: Session, job: DatasetImportJob, dataset: Dataset, user: User) -> dict:
    # Lock the job row so a double click cannot import the same file twice (no-op on SQLite).
    db.refresh(job, with_for_update=True)
    if job.status == "imported":
        raise ValueError("This file has already been imported")
    if job.status != "validated":
        raise ValueError("Validate the file before confirming the import")
    # Re-validate from the stored file (the source of truth) and import chunk by chunk, all in one
    # database transaction: a failure part-way leaves nothing behind.
    kind = job.column_mapping["kind"]
    cache: dict = {}
    outcome: dict = {}
    try:
        for r in _chunks(job, job.column_mapping):
            if kind == "accounts":
                part = importer.import_accounts(db, dataset, r.records, cache=cache, bump=False)
            else:
                part = importer.import_transactions(db, dataset, r.records, job.id, cache=cache, bump=False)
            for k, v in part.items():
                outcome[k] = outcome.get(k, 0) + v
        importer.finish(db, dataset)
        job.status = "imported"
        job.completed_at = datetime.now(UTC)
        job.report = {**job.report, "outcome": outcome}
        audit.record(db, user, "dataset.imported", "dataset", dataset.id, job_id=job.id, **outcome)
        db.commit()
    except Exception:
        db.rollback()
        raise
    from app.services.graph_engine.cache import invalidate
    invalidate(dataset.id)
    return {"job_id": job.id, "dataset_version": dataset.version, "row_count": dataset.row_count, **outcome}


def report_csv(job: DatasetImportJob) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    s = job.report.get("summary", {})
    w.writerow(["# TraceGuard import validation report"])
    w.writerow(["# job", job.id, "file", job.file_name, "sha256", job.file_hash])
    w.writerow(["# total_rows", s.get("total_rows"), "valid_rows", s.get("valid_rows"),
                "rejected_rows", s.get("rejected_rows")])
    if job.report.get("errors_truncated"):
        w.writerow([f"# only the first {MAX_STORED_ERRORS} errors are listed"])
    w.writerow(["row", "field", "code", "message", "value"])
    for e in job.report.get("errors", []):
        w.writerow([e["row"], e["field"], e["code"], e["message"], safe_cell(e["value"])])
    return buf.getvalue()
