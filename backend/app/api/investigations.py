from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.core.db import get_db
from app.models import Alert, Investigation, InvestigationAlert, InvestigationNote, User
from app.repositories.common import get_or_404, iso
from app.services import access, investigation as svc
from app.services.graph_engine import engine

router = APIRouter(prefix="/api/investigations", tags=["investigations"])
# Viewers have no access to investigations; reviewers read and conclude; investigators manage.
read_access = require_role("reviewer")


class InvestigationIn(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(default="", max_length=5000)
    alert_ids: list[int] = Field(default_factory=list, max_length=500)
    priority: Literal["high", "medium", "low"] = "medium"
    assigned_to: int | None = None


class InvestigationPatch(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    status: str | None = None
    priority: Literal["high", "medium", "low"] | None = None
    assigned_to: int | None = None
    conclusion: str | None = None
    conclusion_reasoning: str | None = Field(default=None, max_length=10000)
    disagrees_with_algorithm: bool = False


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    note_type: Literal["note", "observation"] = "note"
    transaction_refs: list[int] = Field(default_factory=list, max_length=200)


class AlertIds(BaseModel):
    alert_ids: list[int] = Field(min_length=1, max_length=500)


def _inv(db: Session, inv_id: int, user: User) -> Investigation:
    inv = get_or_404(db, Investigation, inv_id, "Investigation")
    access.check(db, user, inv.dataset_id, "Investigation")
    return inv


def _alerts_visible(db: Session, user: User, alert_ids: list[int]) -> None:
    hidden = [a.id for a in db.scalars(select(Alert).where(Alert.id.in_(alert_ids)))
              if not access.can_see(db, user, a.dataset_id)]
    if hidden:
        raise HTTPException(404, f"Alerts not found: {', '.join(map(str, hidden))}")


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: InvestigationIn, db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> dict:
    _alerts_visible(db, user, body.alert_ids)
    try:
        inv = svc.create_investigation(db, user, body.title, body.description, body.alert_ids, body.priority, body.assigned_to)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return svc.investigation_detail(db, inv)


@router.get("")
def list_investigations(status_: str | None = Query(default=None, alias="status"), dataset_id: int | None = None, db: Session = Depends(get_db),
                        user: User = Depends(read_access)) -> list[dict]:
    stmt = access.scope(select(Investigation), Investigation, db, user).order_by(Investigation.id.desc())
    if status_:
        stmt = stmt.where(Investigation.status == status_)
    if dataset_id:
        stmt = stmt.where(Investigation.dataset_id == dataset_id)
    users = dict(db.execute(select(User.id, User.username)).all())
    out = []
    for inv in db.scalars(stmt):
        n_alerts = len(db.scalars(select(InvestigationAlert.id).where(InvestigationAlert.investigation_id == inv.id)).all())
        out.append({"id": inv.id, "title": inv.title, "status": inv.status, "priority": inv.priority,
                    "dataset_id": inv.dataset_id, "dataset_deleted": inv.dataset_deleted, "alert_count": n_alerts,
                    "assigned_to": users.get(inv.assigned_to), "conclusion": inv.conclusion,
                    "created_at": iso(inv.created_at), "updated_at": iso(inv.updated_at)})
    return out


@router.get("/{inv_id}")
def get(inv_id: int, db: Session = Depends(get_db), user: User = Depends(read_access)) -> dict:
    return svc.investigation_detail(db, _inv(db, inv_id, user))


@router.patch("/{inv_id}")
def patch(inv_id: int, body: InvestigationPatch, db: Session = Depends(get_db), user: User = Depends(read_access)) -> dict:
    inv = _inv(db, inv_id, user)
    fields = body.model_dump(exclude_unset=True)
    manage_keys = {"title", "description", "status", "priority", "assigned_to"}
    if manage_keys & fields.keys() and user.role.name not in ("investigator", "admin"):
        raise HTTPException(403, "Only investigators can change investigation details; reviewers may record conclusions")
    try:
        svc.update_investigation(db, inv, user, fields)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return svc.investigation_detail(db, inv)


@router.post("/{inv_id}/alerts")
def add_alerts(inv_id: int, body: AlertIds, db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> dict:
    inv = _inv(db, inv_id, user)
    _alerts_visible(db, user, body.alert_ids)
    try:
        svc.add_alerts(db, inv, user, body.alert_ids)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return svc.investigation_detail(db, inv)


@router.post("/{inv_id}/notes", status_code=status.HTTP_201_CREATED)
def add_note(inv_id: int, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(read_access)) -> dict:
    inv = _inv(db, inv_id, user)
    try:
        n = svc.add_note(db, inv, user, body.body, body.note_type, body.transaction_refs)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": n.id, "body": n.body, "note_type": n.note_type, "transaction_refs": n.transaction_refs,
            "created_at": iso(n.created_at)}


@router.patch("/{inv_id}/notes/{note_id}")
def edit_note(inv_id: int, note_id: int, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(read_access)) -> dict:
    _inv(db, inv_id, user)
    n = get_or_404(db, InvestigationNote, note_id, "Note")
    if n.investigation_id != inv_id:
        raise HTTPException(404, "Note not found in this investigation")
    try:
        svc.edit_note(db, n, user, body.body)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    return {"id": n.id, "body": n.body, "edited_at": iso(n.edited_at)}


@router.get("/{inv_id}/graph")
def graph(inv_id: int, include_devices: bool = False, db: Session = Depends(get_db), user: User = Depends(read_access)) -> dict:
    inv = _inv(db, inv_id, user)
    if inv.dataset_id is None:
        raise HTTPException(409, "The dataset behind this investigation was deleted")
    _, accounts, tx_ids = svc.involved(db, inv)
    b = engine.load(db, inv.dataset_id)
    tx = b.tx[b.tx.id.isin(tx_ids)]
    nodes = set(accounts) | set(tx.src.astype(int)) | set(tx.dst.astype(int))
    nodes = set(list(nodes)[: engine.MAX_NODES])
    return engine.serialize(b, tx, nodes, set(accounts), include_devices)
