from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.db import get_db
from app.models import Dataset, DatasetImportJob, Team, User
from app.repositories.common import get_or_404
from app.services import access, audit, datasets as svc
from app.services.detection.runner import active_run, create_run, run_in_background
from app.services.ingestion import workflow
from app.services.ingestion.files import UploadError, save_upload
from app.services.ingestion.mapping import ACCOUNT_FIELDS, PRESETS, REQUIRED_ACCOUNT_FIELDS, \
    REQUIRED_TRANSACTION_FIELDS, TRANSACTION_FIELDS

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    auto_detect: bool = False
    team_id: int | None = None  # restrict to one team; None = visible to all users


class DatasetPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    auto_detect: bool | None = None
    team_id: int | None = None


class ValidateRequest(BaseModel):
    mapping: dict[str, str]
    default_currency: str = Field(default="INR", min_length=3, max_length=3)
    source_timezone: str = Field(default="Asia/Kolkata", max_length=64)


@router.get("/schema")
def canonical_schema(_: User = Depends(get_current_user)) -> dict:
    return {"transactions": {"fields": list(TRANSACTION_FIELDS), "required": REQUIRED_TRANSACTION_FIELDS},
            "accounts": {"fields": list(ACCOUNT_FIELDS), "required": REQUIRED_ACCOUNT_FIELDS},
            "presets": PRESETS}


@router.get("")
def list_datasets(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    stmt = select(Dataset).order_by(Dataset.id.desc())
    if (clause := access.visible_clause(db, user)) is not None:
        stmt = stmt.where(clause)
    return [svc.dataset_out(db, d) for d in db.scalars(stmt)]


def _team_allowed(db: Session, user: User, team_id: int | None) -> None:
    if team_id is None:
        return
    if db.get(Team, team_id) is None:
        raise HTTPException(400, "Unknown team")
    if not access.is_admin(user) and team_id not in access.team_ids(db, user):
        raise HTTPException(403, "You can only assign datasets to a team you belong to")


@router.post("", status_code=status.HTTP_201_CREATED)
def create_dataset(body: DatasetCreate, db: Session = Depends(get_db),
                   user: User = Depends(require_role("investigator"))) -> dict:
    _team_allowed(db, user, body.team_id)
    d = Dataset(name=body.name, description=body.description, source_type="upload",
                retention_days=body.retention_days, auto_detect=body.auto_detect, created_by=user.id,
                team_id=body.team_id)
    db.add(d)
    db.flush()
    audit.record(db, user, "dataset.created", "dataset", d.id, name=d.name)
    db.commit()
    return svc.dataset_out(db, d)


@router.get("/{dataset_id}")
def get_dataset(dataset_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    return svc.dataset_out(db, get_or_404(db, Dataset, dataset_id))


@router.patch("/{dataset_id}")
def update_dataset(dataset_id: int, body: DatasetPatch, db: Session = Depends(get_db),
                   user: User = Depends(require_role("investigator"))) -> dict:
    d = get_or_404(db, Dataset, dataset_id)
    changes = body.model_dump(exclude_unset=True)
    if "team_id" in changes:
        _team_allowed(db, user, changes["team_id"])
    for k, v in changes.items():
        setattr(d, k, v)
    if changes:
        audit.record(db, user, "dataset.updated", "dataset", d.id, **changes)
        db.commit()
    return svc.dataset_out(db, d)


@router.get("/{dataset_id}/quality")
def dataset_quality(dataset_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    return svc.quality(db, get_or_404(db, Dataset, dataset_id))


@router.delete("/{dataset_id}")
def delete_dataset(dataset_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    return {"deleted": dataset_id, "removed": svc.delete_dataset(db, get_or_404(db, Dataset, dataset_id), user)}


@router.post("/purge-expired")
def purge_expired(db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    return {"purged": svc.purge_expired(db, user)}


@router.post("/{dataset_id}/uploads", status_code=status.HTTP_201_CREATED)
def upload(dataset_id: int, file: UploadFile = File(...),
           kind: Literal["transactions", "accounts"] = Form("transactions"),
           db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> dict:
    dataset = get_or_404(db, Dataset, dataset_id)
    try:
        _, sha, fmt, _size = save_upload(file)
        return workflow.create_job(db, dataset, user, file.filename or "upload", sha, fmt, kind)
    except UploadError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


def _job(db: Session, dataset_id: int, job_id: int) -> DatasetImportJob:
    job = get_or_404(db, DatasetImportJob, job_id, "Import job")
    if job.dataset_id != dataset_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import job not found for this dataset")
    return job


@router.post("/{dataset_id}/imports/{job_id}/validate")
def validate(dataset_id: int, job_id: int, body: ValidateRequest, db: Session = Depends(get_db),
             user: User = Depends(require_role("investigator"))) -> dict:
    job = _job(db, dataset_id, job_id)
    try:
        return workflow.validate_job(db, job, user, {k: v for k, v in body.mapping.items() if v},
                                     body.default_currency, body.source_timezone)
    except (ValueError, UploadError) as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.post("/{dataset_id}/imports/{job_id}/confirm")
def confirm(dataset_id: int, job_id: int, background: BackgroundTasks, db: Session = Depends(get_db),
            user: User = Depends(require_role("investigator"))) -> dict:
    job = _job(db, dataset_id, job_id)
    dataset = get_or_404(db, Dataset, dataset_id)
    try:
        out = workflow.confirm_job(db, job, dataset, user)
    except (ValueError, UploadError) as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    out["detection_run_id"] = None
    if dataset.auto_detect and dataset.row_count and active_run(db, dataset.id) is None:
        run = create_run(db, dataset.id, user)
        background.add_task(run_in_background, run.id, user.id)
        out["detection_run_id"] = run.id
    return out


@router.get("/{dataset_id}/imports/{job_id}/report.csv", response_class=PlainTextResponse)
def import_report(dataset_id: int, job_id: int, db: Session = Depends(get_db),
                  _: User = Depends(get_current_user)) -> PlainTextResponse:
    job = _job(db, dataset_id, job_id)
    return PlainTextResponse(workflow.report_csv(job), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="import-{job.id}-validation.csv"'})
