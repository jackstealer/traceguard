"""User administration: list, change role, deactivate, reset password, reset MFA."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.db import get_db
from app.core.security import hash_password
from app.models import Role, User
from app.repositories.common import get_or_404, iso
from app.schemas.auth import PasswordReset, UserUpdate
from app.services import audit

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("")
def list_users(db: Session = Depends(get_db), me: User = Depends(get_current_user)) -> list[dict]:
    admin = me.role.name == "admin"
    out = []
    for u in db.scalars(select(User).order_by(User.username)):
        if u.pending_approval and not admin:
            continue
        row = {"id": u.id, "username": u.username, "role": u.role.name, "is_active": u.is_active}
        if admin:
            row |= {"email": u.email, "mfa_enabled": bool(u.totp_secret), "last_login_at": iso(u.last_login_at),
                    "locked_until": iso(u.locked_until), "created_at": iso(u.created_at),
                    "pending": u.pending_approval}
        out.append(row)
    return out


def _active_admins(db: Session) -> int:
    return db.scalar(select(func.count(User.id)).join(Role).where(Role.name == "admin", User.is_active.is_(True)))


@router.patch("/{user_id}")
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db),
                admin: User = Depends(require_role("admin"))) -> dict:
    u = get_or_404(db, User, user_id, "User")
    changes = {}
    losing_admin = (u.role.name == "admin" and u.is_active and
                    ((body.role and body.role != "admin") or body.is_active is False))
    if losing_admin and _active_admins(db) <= 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot remove the last active admin")
    if body.role and body.role != u.role.name:
        changes["role"] = [u.role.name, body.role]
        u.role = db.scalar(select(Role).where(Role.name == body.role))
    if body.is_active is not None and body.is_active != u.is_active:
        changes["is_active"] = [u.is_active, body.is_active]
        u.is_active = body.is_active
        if body.is_active:
            u.signup_pending = False
            u.locked_until, u.failed_logins = None, 0
    if body.email is not None and body.email != u.email:
        changes["email"] = "changed"
        u.email = body.email or None
    if "role" in changes or "is_active" in changes:
        u.token_version = (u.token_version or 0) + 1  # existing sessions must pick up the change
    if changes:
        audit.record(db, admin, "user.updated", "user", u.id, **changes)
        db.commit()
    return {"id": u.id, "username": u.username, "role": u.role.name, "is_active": u.is_active}


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def decline_signup(user_id: int, db: Session = Depends(get_db), admin: User = Depends(require_role("admin"))) -> None:
    """Decline a sign-up request. Accounts that were ever approved are disabled instead, to keep their history."""
    u = get_or_404(db, User, user_id, "User")
    if u.is_active or not u.signup_pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a waiting sign-up request can be declined")
    audit.record(db, admin, "user.signup_declined", "user", u.id, username=u.username)
    db.delete(u)
    db.commit()


@router.post("/{user_id}/reset-password")
def reset_password(user_id: int, body: PasswordReset, db: Session = Depends(get_db),
                   admin: User = Depends(require_role("admin"))) -> dict:
    u = get_or_404(db, User, user_id, "User")
    u.password_hash = hash_password(body.new_password)
    u.token_version = (u.token_version or 0) + 1
    u.locked_until, u.failed_logins = None, 0
    audit.record(db, admin, "user.password_reset", "user", u.id)
    db.commit()
    return {"id": u.id, "password_reset": True}


@router.post("/{user_id}/reset-mfa")
def reset_mfa(user_id: int, db: Session = Depends(get_db), admin: User = Depends(require_role("admin"))) -> dict:
    """For a user who lost their authenticator device."""
    u = get_or_404(db, User, user_id, "User")
    u.totp_secret = u.totp_pending = None
    u.token_version = (u.token_version or 0) + 1
    audit.record(db, admin, "user.mfa_reset", "user", u.id)
    db.commit()
    return {"id": u.id, "mfa_enabled": False}
