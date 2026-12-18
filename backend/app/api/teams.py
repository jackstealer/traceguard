"""Teams: datasets assigned to a team are visible only to its members (and admins)."""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.db import get_db
from app.models import Dataset, Team, TeamMember, User
from app.repositories.common import get_or_404, iso
from app.services import access, audit

router = APIRouter(prefix="/api/teams", tags=["teams"])


class TeamIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str = Field(default="", max_length=500)


class TeamPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class Members(BaseModel):
    user_ids: list[int] = Field(default_factory=list, max_length=1000)


def team_out(db: Session, t: Team) -> dict:
    members = db.execute(select(User.id, User.username).join(TeamMember, TeamMember.user_id == User.id)
                         .where(TeamMember.team_id == t.id).order_by(User.username)).all()
    n_ds = db.scalar(select(func.count()).select_from(Dataset).where(Dataset.team_id == t.id))
    return {"id": t.id, "name": t.name, "description": t.description, "created_at": iso(t.created_at),
            "members": [{"id": i, "username": u} for i, u in members], "datasets": n_ds}


@router.get("")
def list_teams(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    """Admins see every team; everyone else sees the teams they belong to."""
    stmt = select(Team).order_by(Team.name)
    if not access.is_admin(user):
        stmt = stmt.where(Team.id.in_(access.team_ids(db, user) or {-1}))
    return [team_out(db, t) for t in db.scalars(stmt)]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_team(body: TeamIn, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    if db.scalar(select(Team).where(func.lower(Team.name) == body.name.strip().lower())):
        raise HTTPException(409, "A team with that name already exists")
    t = Team(name=body.name.strip(), description=body.description)
    db.add(t)
    db.flush()
    audit.record(db, user, "team.created", "team", t.id, name=t.name)
    db.commit()
    return team_out(db, t)


@router.patch("/{team_id}")
def update_team(team_id: int, body: TeamPatch, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    t = get_or_404(db, Team, team_id, "Team")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for k, v in changes.items():
        setattr(t, k, v.strip() if isinstance(v, str) else v)
    if changes:
        audit.record(db, user, "team.updated", "team", t.id, **changes)
        db.commit()
    return team_out(db, t)


@router.put("/{team_id}/members")
def set_members(team_id: int, body: Members, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    t = get_or_404(db, Team, team_id, "Team")
    wanted = set(body.user_ids)
    found = set(db.scalars(select(User.id).where(User.id.in_(wanted)))) if wanted else set()
    if wanted - found:
        raise HTTPException(400, f"Unknown users: {', '.join(map(str, sorted(wanted - found)))}")
    before = set(db.scalars(select(TeamMember.user_id).where(TeamMember.team_id == t.id)))
    db.execute(delete(TeamMember).where(TeamMember.team_id == t.id, TeamMember.user_id.not_in(wanted or {-1})))
    for uid in wanted - before:
        db.add(TeamMember(team_id=t.id, user_id=uid))
    audit.record(db, user, "team.members_set", "team", t.id, added=sorted(wanted - before), removed=sorted(before - wanted))
    db.commit()
    return team_out(db, t)


@router.delete("/{team_id}")
def delete_team(team_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    """Datasets of a deleted team become visible to everyone again, so this needs an explicit empty team."""
    t = get_or_404(db, Team, team_id, "Team")
    if db.scalar(select(func.count()).select_from(Dataset).where(Dataset.team_id == t.id)):
        raise HTTPException(409, "Move or unassign this team's datasets first; deleting it would expose them to all users")
    audit.record(db, user, "team.deleted", "team", t.id, name=t.name)
    db.delete(t)
    db.commit()
    return {"deleted": team_id}
