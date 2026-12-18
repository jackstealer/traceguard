"""Dataset-level access control.

A dataset with no team is visible to every signed-in user (the behaviour before teams existed).
A dataset assigned to a team is visible only to that team's members and to admins. Anything hanging
off a dataset (alerts, runs, transactions, investigations, reports) inherits its dataset's visibility.
Hidden datasets answer 404, not 403, so their existence is not disclosed."""
from fastapi import Depends, HTTPException, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import bearer, get_current_user_optional
from app.core.db import get_db
from app.models import Dataset, TeamMember, User


def is_admin(user: User) -> bool:
    return user.role.name == "admin"


def team_ids(db: Session, user: User) -> set[int]:
    return set(db.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user.id)))


def visible_clause(db: Session, user: User):
    """SQL condition on Dataset rows the user may see, or None when they see everything."""
    if is_admin(user):
        return None
    teams = team_ids(db, user)
    return or_(Dataset.team_id.is_(None), Dataset.team_id.in_(teams)) if teams else Dataset.team_id.is_(None)


def visible_ids(db: Session, user: User):
    """A subquery of visible dataset ids, or None for 'all'. Use as Model.dataset_id.in_(...)."""
    clause = visible_clause(db, user)
    return None if clause is None else select(Dataset.id).where(clause)


def can_see(db: Session, user: User, dataset_id: int | None) -> bool:
    if dataset_id is None or is_admin(user):
        return True
    team = db.scalar(select(Dataset.team_id).where(Dataset.id == dataset_id))
    return team is None or team in team_ids(db, user)


def check(db: Session, user: User, dataset_id: int | None, what: str = "Dataset") -> None:
    if not can_see(db, user, dataset_id):
        raise HTTPException(404, f"{what} not found")


def scope(stmt, model, db: Session, user: User):
    """Restrict a select on a model with a dataset_id column to visible datasets."""
    ids = visible_ids(db, user)
    return stmt if ids is None else stmt.where(model.dataset_id.in_(ids))


def dataset_param_guard(request: Request, db: Session = Depends(get_db),
                        creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
    """Router-level guard: any request carrying dataset_id in its path or query string is checked.
    The token is only resolved when a dataset_id is present; unauthenticated requests pass here and
    are rejected by the route's own auth dependency."""
    raw = request.path_params.get("dataset_id") or request.query_params.get("dataset_id")
    if not raw or creds is None:
        return
    try:
        dataset_id = int(raw)
    except ValueError:
        return  # the route's own validation answers 422
    user = get_current_user_optional(creds, db)
    if user is not None:
        check(db, user, dataset_id)
