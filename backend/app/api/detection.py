from datetime import datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.db import get_db
from app.models import Account, Dataset, DetectionRule, DetectionRun, ModelVersion, User
from app.repositories.common import get_or_404, iso
from app.services import access
from app.services.detection import registry
from app.services.detection.runner import active_run, compare_runs, create_run, run_in_background

router = APIRouter(prefix="/api", tags=["detection"])


class RunRequest(BaseModel):
    dataset_id: int
    scope: Literal["full", "date_range", "accounts"] = "full"
    date_from: datetime | None = None
    date_to: datetime | None = None
    accounts: list[str] = Field(default_factory=list, max_length=500)  # source account IDs


class RuleUpdate(BaseModel):
    parameters: dict | None = None
    enabled: bool | None = None
    severity: dict | None = None
    change_note: str = Field(min_length=3, max_length=1000)


class ScoringUpdate(BaseModel):
    weights: dict


def run_out(r: DetectionRun) -> dict:
    return {"id": r.id, "dataset_id": r.dataset_id, "dataset_version": r.dataset_version, "status": r.status,
            "scope": r.scope, "rule_versions": r.rule_versions, "scoring_version": r.scoring_version,
            "model_versions": r.model_versions, "stats": r.stats, "error": r.error,
            "started_at": iso(r.started_at), "finished_at": iso(r.finished_at)}


@router.post("/detection/run", status_code=status.HTTP_202_ACCEPTED)
def run(body: RunRequest, background: BackgroundTasks, db: Session = Depends(get_db),
        user: User = Depends(require_role("investigator"))) -> dict:
    """Queue a run and return at once; poll GET /api/detection/runs/{id} until status is completed or failed."""
    access.check(db, user, body.dataset_id)
    dataset = get_or_404(db, Dataset, body.dataset_id)
    if not dataset.row_count:
        raise HTTPException(400, "Dataset has no transactions to analyse")
    if (busy := active_run(db, dataset.id)) is not None:
        raise HTTPException(409, f"Detection run {busy.id} is already {busy.status} for this dataset")
    scope: dict = {"type": body.scope}
    if body.scope == "date_range":
        if not (body.date_from or body.date_to):
            raise HTTPException(400, "date_range scope needs date_from and/or date_to")
        scope.update(date_from=iso(body.date_from), date_to=iso(body.date_to))
    elif body.scope == "accounts":
        ids = dict(db.execute(select(Account.external_id, Account.id).where(
            Account.dataset_id == dataset.id, Account.external_id.in_(body.accounts))).all())
        missing = set(body.accounts) - set(ids)
        if not body.accounts or missing:
            raise HTTPException(400, f"Unknown accounts: {', '.join(sorted(missing)) or '(none given)'}")
        scope.update(account_ids=sorted(ids.values()), accounts=sorted(ids))
    r = create_run(db, dataset.id, user, scope)
    background.add_task(run_in_background, r.id, user.id)
    return run_out(r)


@router.get("/detection/runs")
def runs(dataset_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    stmt = access.scope(select(DetectionRun), DetectionRun, db, user).order_by(DetectionRun.id.desc()).limit(200)
    if dataset_id:
        stmt = stmt.where(DetectionRun.dataset_id == dataset_id)
    return [run_out(r) for r in db.scalars(stmt)]


@router.get("/detection/runs/compare")
def compare(a: int, b: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    ra, rb = get_or_404(db, DetectionRun, a, "Run"), get_or_404(db, DetectionRun, b, "Run")
    access.check(db, user, ra.dataset_id, "Run")
    if ra.dataset_id != rb.dataset_id:
        raise HTTPException(400, "Runs belong to different datasets")
    return compare_runs(db, ra, rb)


@router.get("/detection/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    r = get_or_404(db, DetectionRun, run_id, "Run")
    access.check(db, user, r.dataset_id, "Run")
    return run_out(r)


@router.get("/rules")
def rules(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> list[dict]:
    return [registry.rule_out(r) for r in registry.current_rules(db)]


@router.get("/rules/{rule_key}/history")
def rule_history(rule_key: str, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> list[dict]:
    rows = db.scalars(select(DetectionRule).where(DetectionRule.rule_key == rule_key).order_by(DetectionRule.version.desc())).all()
    if not rows:
        raise HTTPException(404, f"Rule '{rule_key}' not found")
    return [registry.rule_out(r) for r in rows]


@router.put("/rules/{rule_key}")
def update_rule(rule_key: str, body: RuleUpdate, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    try:
        return registry.rule_out(registry.update_rule(db, rule_key, user, body.parameters, body.enabled, body.severity, body.change_note))
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/scoring")
def scoring(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    s = registry.current_scoring(db)
    return {"version": s.version, "weights": s.weights, "created_at": iso(s.created_at)}


@router.put("/scoring")
def update_scoring(body: ScoringUpdate, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    try:
        s = registry.update_scoring(db, user, body.weights)
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    return {"version": s.version, "weights": s.weights}


@router.get("/models")
def models(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> list[dict]:
    return [{"id": m.id, "name": m.name, "version": m.version, "model_type": m.model_type,
             "training_dataset_id": m.training_dataset_id, "feature_definitions": m.feature_definitions,
             "config": m.config, "metrics": m.metrics, "limitations": m.limitations, "trained_at": iso(m.trained_at)}
            for m in db.scalars(select(ModelVersion).order_by(ModelVersion.id.desc()).limit(200))]
