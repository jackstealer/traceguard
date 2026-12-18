import io
import zipfile

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.db import get_db
from app.models import DetectionRun, SimulationExperiment, User
from app.repositories.common import get_or_404, iso
from app.services import access
from app.services import audit
from app.services.detection.runner import run_detection
from app.services.evaluation import metrics
from app.services.simulation.generator import PATTERN_TYPES, PRESETS, SimConfig, fingerprint
from app.services.simulation.generator import generate as generate_data
from app.services.simulation.service import create_synthetic_dataset

router = APIRouter(prefix="/api/simulator", tags=["simulator"])


class GenerateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    preset: str | None = None
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    n_accounts: int | None = None
    n_customers: int | None = None
    n_normal_transactions: int | None = None
    start_date: str | None = None
    days: int | None = None
    amount_scale: float | None = None
    patterns: dict[str, int] | None = None
    benign_shared_devices: int | None = Field(default=None, ge=0, le=100)


def experiment_out(e: SimulationExperiment) -> dict:
    return {"id": e.id, "name": e.name, "dataset_id": e.dataset_id, "seed": e.seed, "config": e.config,
            "generator_version": e.generator_version, "data_fingerprint": e.data_fingerprint,
            "evaluations": e.evaluations, "created_at": iso(e.created_at)}


@router.get("/presets")
def presets(_: User = Depends(get_current_user)) -> dict:
    return {"presets": PRESETS, "pattern_types": PATTERN_TYPES, "defaults": SimConfig().to_dict()}


@router.post("/generate", status_code=status.HTTP_201_CREATED)
def generate(body: GenerateRequest, db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> dict:
    if body.preset and body.preset not in PRESETS:
        raise HTTPException(400, f"Unknown preset '{body.preset}'")
    params = {**(PRESETS[body.preset] if body.preset else {}),
              **body.model_dump(exclude_none=True, exclude={"name", "preset"})}
    cfg = SimConfig(**params)
    try:
        cfg.validate()
    except ValueError as e:
        raise HTTPException(400, str(e))
    name = body.name or f"Synthetic {body.preset or 'custom'} (seed {cfg.seed})"
    dataset, exp = create_synthetic_dataset(db, user, cfg, name)
    return {"dataset_id": dataset.id, "transactions": dataset.row_count, "experiment": experiment_out(exp)}


@router.get("/experiments")
def experiments(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    stmt = access.scope(select(SimulationExperiment), SimulationExperiment, db, user)
    return [experiment_out(e) for e in db.scalars(stmt.order_by(SimulationExperiment.id.desc()))]


def _exp(db: Session, user: User, exp_id: int) -> SimulationExperiment:
    e = get_or_404(db, SimulationExperiment, exp_id, "Experiment")
    access.check(db, user, e.dataset_id, "Experiment")
    return e


@router.get("/experiments/{exp_id}")
def experiment(exp_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return experiment_out(_exp(db, user, exp_id))


class EvaluateRequest(BaseModel):
    experiment_id: int
    detection_run_id: int | None = None  # default: run detection now with the current rules


@router.post("/evaluate")
def evaluate(body: EvaluateRequest, db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> dict:
    exp = _exp(db, user, body.experiment_id)
    if exp.dataset_id is None:
        raise HTTPException(409, "The experiment's dataset was deleted")
    run = get_or_404(db, DetectionRun, body.detection_run_id, "Run") if body.detection_run_id \
        else run_detection(db, exp.dataset_id, user)  # detection never sees labels; evaluation happens after
    try:
        result = metrics.evaluate(db, exp, run)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit.record(db, user, "simulation.evaluated", "simulation_experiment", exp.id, run_id=run.id,
                 precision=result["methods"]["combined_alerts"]["precision"],
                 recall=result["methods"]["combined_alerts"]["recall"])
    db.commit()
    return result


@router.get("/experiments/{exp_id}/export")
def export(exp_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> Response:
    """Zip of the generated transactions, accounts and (separately) the evaluation labels."""
    exp = _exp(db, user, exp_id)
    accounts_df, tx_df, truth = generate_data(SimConfig(**exp.config))
    if fingerprint(tx_df, truth) != exp.data_fingerprint:
        raise HTTPException(409, "Regenerated data does not match the stored fingerprint (generator changed)")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("transactions.csv", tx_df.to_csv(index=False))
        z.writestr("accounts.csv", accounts_df.to_csv(index=False))
        z.writestr("labels_evaluation_only.csv", pd.DataFrame(
            [{**{k: v for k, v in t.items() if k != "details"}, "role": t["details"].get("role")} for t in truth]).to_csv(index=False))
        z.writestr("README.txt", f"TraceGuard synthetic experiment {exp.id}\nseed={exp.seed} generator={exp.generator_version}\n"
                                 f"fingerprint={exp.data_fingerprint}\nSynthetic data: no real people or accounts.\n"
                                 "labels_evaluation_only.csv must never be used as a detection input.\n")
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="experiment-{exp.id}.zip"'})
