from datetime import UTC, datetime
from typing import Literal

import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.db import get_db
from app.models import Account, Alert, AuditEvent, User
from app.repositories.common import get_or_404, iso, page_params
from app.services import access, audit as audit_svc, investigation as svc
from app.services.workflow_safety import safe_cell

router = APIRouter(prefix="/api", tags=["alerts"])


class AlertPatch(BaseModel):
    status: str | None = None
    assigned_to: int | None = None
    note: str = Field(default="", max_length=2000)


class BulkPatch(BaseModel):
    alert_ids: list[int] = Field(min_length=1, max_length=500)
    status: str | None = None
    assigned_to: int | None = None
    note: str = Field(default="", max_length=2000)


class ClosureDecision(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=2000)


class FeedbackIn(BaseModel):
    feedback: str
    explanation: str = Field(default="", max_length=5000)


@router.get("/alerts")
def list_alerts(
    dataset_id: int | None = None, status: str | None = None, priority: str | None = None,
    category: str | None = None, account: str | None = None, run_id: int | None = None,
    assigned_to: int | None = None, min_completeness: float | None = None, max_completeness: float | None = None,
    date_from: datetime | None = None, date_to: datetime | None = None, q: str | None = Query(default=None, max_length=200),
    open_only: bool = False, overdue: bool = False, mine: bool = False, pending_approval: bool = False,
    sort: Literal["-priority_score", "priority_score", "-created_at", "created_at", "-completeness_score", "-evidence_score"] = "-priority_score",
    page: int = 1, page_size: int = 50, db: Session = Depends(get_db), me: User = Depends(get_current_user),
) -> dict:
    stmt = access.scope(select(Alert), Alert, db, me)
    if overdue:
        stmt = stmt.where(~Alert.status.like("closed%"), Alert.due_at < datetime.now(UTC))
    if mine:
        stmt = stmt.where(Alert.assigned_to == me.id)
    if pending_approval:
        stmt = stmt.where(Alert.pending_status.is_not(None))
    if dataset_id:
        stmt = stmt.where(Alert.dataset_id == dataset_id)
    if status:
        stmt = stmt.where(Alert.status == status)
    if open_only:
        stmt = stmt.where(~Alert.status.like("closed%"))
    if priority:
        stmt = stmt.where(Alert.priority == priority)
    if category:
        stmt = stmt.where(Alert.category == category)
    if run_id:
        stmt = stmt.where(Alert.detection_run_id == run_id)
    if assigned_to:
        stmt = stmt.where(Alert.assigned_to == assigned_to)
    if min_completeness is not None:
        stmt = stmt.where(Alert.completeness_score >= min_completeness)
    if max_completeness is not None:
        stmt = stmt.where(Alert.completeness_score <= max_completeness)
    if date_from:
        stmt = stmt.where(Alert.last_activity >= date_from)
    if date_to:
        stmt = stmt.where(Alert.first_activity <= date_to)
    if q:
        stmt = stmt.where(Alert.title.ilike(f"%{q}%"))
    if account:
        ids = db.scalars(select(Account.id).where(Account.external_id == account)).all()
        if not ids:
            return {"total": 0, "page": page, "page_size": page_size, "items": []}
        # shortcut: account_ids is a JSON list, so membership is filtered in Python within the
        # account's dataset(s); move to a join table if alert volumes grow large.
        stmt = stmt.where(Alert.dataset_id.in_(select(Account.dataset_id).where(Account.id.in_(ids))))
        rows = [a for a in db.scalars(stmt) if a.primary_account_id in ids or set(a.account_ids) & set(ids)]
    else:
        rows = None
    col = getattr(Alert, sort.lstrip("-"))
    if rows is None:
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        offset, limit = page_params(page, page_size)
        rows = db.scalars(stmt.order_by(col.desc() if sort.startswith("-") else col.asc(), Alert.id).offset(offset).limit(limit)).all()
    else:
        total = len(rows)
        rows.sort(key=lambda a: getattr(a, sort.lstrip("-")), reverse=sort.startswith("-"))
        offset, limit = page_params(page, page_size)
        rows = rows[offset:offset + limit]
    names = svc.ext_ids(db, [a.primary_account_id for a in rows])
    return {"total": total, "page": page, "page_size": limit, "items": [svc.alert_summary(a, names) for a in rows],
            "statuses": svc.ALERT_STATUSES}


@router.post("/alerts/bulk")
def bulk_update(body: BulkPatch, db: Session = Depends(get_db), user: User = Depends(require_role("reviewer"))) -> dict:
    """Apply one status and/or assignee change to many alerts in a single transaction (all or nothing)."""
    if body.status is None and body.assigned_to is None:
        raise HTTPException(400, "Nothing to change: give a status and/or assigned_to")
    alerts = [a for a in db.scalars(select(Alert).where(Alert.id.in_(body.alert_ids)))
              if access.can_see(db, user, a.dataset_id)]
    missing = set(body.alert_ids) - {a.id for a in alerts}
    if missing:
        raise HTTPException(404, f"Alerts not found: {', '.join(map(str, sorted(missing)))}")
    try:
        for a in alerts:
            svc.set_alert_status(db, a, user, body.status, body.assigned_to, body.note, commit=False)
    except ValueError as e:
        db.rollback()
        raise HTTPException(400, str(e))
    db.commit()
    return {"updated": len(alerts)}


@router.get("/alerts/groups")
def alert_groups(dataset_id: int, run_id: int | None = None, db: Session = Depends(get_db),
                 _: User = Depends(get_current_user)) -> list[dict]:
    return svc.suggest_groups(db, dataset_id, run_id)


@router.get("/alerts/{alert_id}")
def get_alert(alert_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return svc.alert_detail(db, _alert(db, user, alert_id))


def _alert(db: Session, user: User, alert_id: int) -> Alert:
    a = get_or_404(db, Alert, alert_id, "Alert")
    access.check(db, user, a.dataset_id, "Alert")
    return a


@router.patch("/alerts/{alert_id}")
def patch_alert(alert_id: int, body: AlertPatch, db: Session = Depends(get_db), user: User = Depends(require_role("reviewer"))) -> dict:
    a = _alert(db, user, alert_id)
    try:
        svc.set_alert_status(db, a, user, body.status, body.assigned_to, body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return svc.alert_detail(db, a)


@router.post("/alerts/{alert_id}/closure")
def closure_decision(alert_id: int, body: ClosureDecision, db: Session = Depends(get_db),
                     user: User = Depends(require_role("reviewer"))) -> dict:
    """Four-eyes: a second reviewer approves or rejects a pending closure."""
    a = _alert(db, user, alert_id)
    try:
        svc.decide_closure(db, a, user, body.approve, body.note)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return svc.alert_detail(db, a)


@router.post("/alerts/{alert_id}/feedback", status_code=201)
def feedback(alert_id: int, body: FeedbackIn, db: Session = Depends(get_db), user: User = Depends(require_role("reviewer"))) -> dict:
    a = _alert(db, user, alert_id)
    try:
        f = svc.add_feedback(db, a, user, body.feedback, body.explanation)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": f.id, "alert_id": a.id, "feedback": f.feedback, "explanation": f.explanation,
            "user": user.username, "created_at": iso(f.created_at)}


@router.get("/audit/export.csv", response_class=PlainTextResponse)
def audit_export(date_from: datetime | None = None, date_to: datetime | None = None, db: Session = Depends(get_db),
                 user: User = Depends(require_role("admin"))) -> PlainTextResponse:
    """Full audit trail as CSV for auditors (at most 200,000 rows per export; narrow the dates for more)."""
    stmt = select(AuditEvent).order_by(AuditEvent.id)
    if date_from:
        stmt = stmt.where(AuditEvent.created_at >= date_from)
    if date_to:
        stmt = stmt.where(AuditEvent.created_at <= date_to)
    users = dict(db.execute(select(User.id, User.username)).all())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "created_at", "user", "action", "entity_type", "entity_id", "details"])
    for e in db.scalars(stmt.limit(200_000)):
        w.writerow([e.id, iso(e.created_at), safe_cell(users.get(e.user_id, "")), e.action, e.entity_type,
                    safe_cell(e.entity_id), safe_cell(json.dumps(e.details, default=str))])
    audit_svc.record(db, user, "audit.exported", "audit", None, date_from=iso(date_from), date_to=iso(date_to))
    db.commit()
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="traceguard-audit.csv"'})


@router.get("/audit")
def audit_log(entity_type: str | None = None, entity_id: str | None = None, action: str | None = None,
              page: int = 1, page_size: int = 100, db: Session = Depends(get_db),
              user: User = Depends(require_role("reviewer"))) -> dict:
    stmt = select(AuditEvent)
    if entity_type:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    if user.role.name != "admin" and not (entity_type and entity_id):
        raise HTTPException(403, "Only admins can browse the full audit log")
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    offset, limit = page_params(page, page_size)
    users = dict(db.execute(select(User.id, User.username)).all())
    rows = db.scalars(stmt.order_by(AuditEvent.id.desc()).offset(offset).limit(limit)).all()
    return {"total": total, "items": [{"id": e.id, "user": users.get(e.user_id), "action": e.action,
                                       "entity_type": e.entity_type, "entity_id": e.entity_id, "details": e.details,
                                       "created_at": iso(e.created_at)} for e in rows]}
