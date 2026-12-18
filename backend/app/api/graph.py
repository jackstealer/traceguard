from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.db import get_db
from app.models import Alert, User
from app.services.graph_engine import engine
from app.services.graph_engine.engine import Filters

router = APIRouter(prefix="/api/graph", tags=["graph"])


def filters(date_from: datetime | None = None, date_to: datetime | None = None, min_amount: float | None = None,
            max_amount: float | None = None, currency: str | None = None, channel: str | None = None,
            account_type: str | None = None, status: str | None = "completed") -> Filters:
    return Filters(date_from, date_to, min_amount, max_amount, currency, channel, account_type, status or None)


def bundle(db: Session, dataset_id: int):
    try:
        return engine.load(db, dataset_id)
    except LookupError as e:
        raise HTTPException(404, str(e))


def resolve(b, account: str) -> int:
    """Accepts the source account ID, falling back to the internal numeric ID."""
    pk = b.pk(account)
    if pk is None and account.isdigit() and int(account) in b.accounts.index:
        pk = int(account)
    if pk is None:
        raise HTTPException(404, f"Account '{account}' not found in dataset")
    return pk


@router.get("/network")
def network(dataset_id: int, limit: int = Query(150, ge=1, le=engine.MAX_NODES), alert_status: str | None = None,
            include_devices: bool = False, f: Filters = Depends(filters), db: Session = Depends(get_db),
            _: User = Depends(get_current_user)) -> dict:
    b = bundle(db, dataset_id)
    focus = None
    if alert_status:
        stmt = select(Alert.account_ids).where(Alert.dataset_id == dataset_id)
        if alert_status != "any":
            stmt = stmt.where(Alert.status == alert_status)
        focus = {int(a) for ids in db.scalars(stmt) for a in ids}
        if not focus:
            return {"nodes": [], "edges": [], "total_nodes": 0, "truncated": False, "node_limit": limit}
    return engine.network(b, f, limit, focus, include_devices)


@router.get("/neighborhood/{account}")
def neighborhood(account: str, dataset_id: int, hops: int = Query(2, ge=1, le=4),
                 limit: int = Query(150, ge=1, le=engine.MAX_NODES), include_devices: bool = False,
                 f: Filters = Depends(filters), db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    b = bundle(db, dataset_id)
    return engine.neighborhood(b, resolve(b, account), hops, f, limit, include_devices)


@router.get("/paths")
def paths(dataset_id: int, source: str, target: str, max_hops: int = Query(4, ge=1, le=6),
          f: Filters = Depends(filters), db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    b = bundle(db, dataset_id)
    return engine.paths(b, resolve(b, source), resolve(b, target), max_hops, f)


@router.get("/flow/{account}")
def flow(account: str, dataset_id: int, hops: int = Query(3, ge=1, le=6), window_hours: float = Query(72, gt=0, le=720),
         f: Filters = Depends(filters), db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    b = bundle(db, dataset_id)
    return engine.trace_flow(b, resolve(b, account), hops, window_hours, f)


@router.get("/metrics")
def metrics(dataset_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    return engine.metrics(bundle(db, dataset_id))


@router.get("/snapshots")
def snapshots(dataset_id: int, freq: str = Query("W", pattern="^(D|W|M)$"), db: Session = Depends(get_db),
              _: User = Depends(get_current_user)) -> list[dict]:
    return engine.snapshots(bundle(db, dataset_id), freq)


@router.get("/timeline/{account}")
def relationship_timeline(account: str, dataset_id: int, db: Session = Depends(get_db),
                          _: User = Depends(get_current_user)) -> list[dict]:
    b = bundle(db, dataset_id)
    return engine.account_relationship_timeline(b, resolve(b, account))
