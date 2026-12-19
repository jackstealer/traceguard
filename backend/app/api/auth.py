from datetime import UTC, datetime, timedelta

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_current_user_optional
from app.core.config import get_settings
from app.core.db import get_db
from app.core.ratelimit import limiter
from app.core.security import (
    create_access_token, create_mfa_token, decode_mfa_token, hash_password, new_totp_secret, totp_uri,
    verify_password, verify_totp,
)
from app.models import Role, User
from app.schemas.auth import (
    LoginRequest, MfaLoginRequest, PasswordChange, RegisterRequest, SignupRequest, TokenOut, TotpCode, UserOut,
)
from app.services import audit

router = APIRouter(prefix="/api/auth", tags=["auth"])

MAX_PENDING_SIGNUPS = 200  # strangers cannot fill the user list


def user_out(user: User) -> UserOut:
    return UserOut(id=user.id, username=user.username, email=user.email, role=user.role.name,
                   is_active=user.is_active, created_at=user.created_at, mfa_enabled=bool(user.totp_secret),
                   last_login_at=user.last_login_at)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt  # SQLite drops tzinfo


@router.get("/bootstrap-status")
def bootstrap_status(db: Session = Depends(get_db)) -> dict:
    """Tells the login page whether the first (admin) account still needs creating, and if sign-up is open."""
    return {"needs_setup": db.scalar(select(func.count(User.id))) == 0, "signup": get_settings().signup_enabled}


def _lock_registration(db: Session) -> None:
    if db.bind.dialect.name == "postgresql":
        # Serialise registrations so two simultaneous "first" accounts cannot both become admin.
        db.execute(text("SELECT pg_advisory_xact_lock(7311)"))


def _require_free_username(db: Session, username: str) -> None:
    if db.scalar(select(User).where(func.lower(User.username) == username.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already taken")


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(limiter("register", 20, 60))])
def register(body: RegisterRequest, db: Session = Depends(get_db),
             actor: User | None = Depends(get_current_user_optional)) -> UserOut:
    """The very first account becomes admin. After that only admins can create users."""
    _lock_registration(db)
    is_first = db.scalar(select(func.count(User.id))) == 0
    if is_first:
        role_name = "admin"
    elif actor is None or actor.role.name != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin can create accounts")
    else:
        role_name = body.role or "viewer"

    _require_free_username(db, body.username)

    role = db.scalar(select(Role).where(Role.name == role_name))
    user = User(username=body.username, email=body.email,
                password_hash=hash_password(body.password), role=role)
    db.add(user)
    db.flush()
    audit.record(db, actor or user, "user.created", "user", user.id, role=role_name)
    db.commit()
    return user_out(user)


@router.post("/signup", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(limiter("signup", 5, 3600))])
def signup(body: SignupRequest, db: Session = Depends(get_db)) -> dict:
    """Request an account. It is read-only and cannot sign in until an admin approves it."""
    if not get_settings().signup_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin can create accounts")
    _lock_registration(db)
    if db.scalar(select(func.count(User.id))) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "Create the administrator account first")
    if db.scalar(select(func.count(User.id)).where(User.signup_pending)) >= MAX_PENDING_SIGNUPS:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Too many requests are waiting; ask an administrator")
    _require_free_username(db, body.username)
    user = User(username=body.username, password_hash=hash_password(body.password), is_active=False,
                signup_pending=True, role=db.scalar(select(Role).where(Role.name == "viewer")))
    db.add(user)
    db.flush()
    audit.record(db, None, "user.signup_requested", "user", user.id, username=user.username)
    db.commit()
    return {"pending": True}


def _issue(db: Session, user: User) -> TokenOut:
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, datetime.now(UTC)
    audit.record(db, user, "user.login", "user", user.id)
    db.commit()
    return TokenOut(access_token=create_access_token(user.id, user.role.name, user.token_version or 0),
                    user=user_out(user))


@router.post("/login", response_model=TokenOut, dependencies=[Depends(limiter("login", 10, 60))])
def login(body: LoginRequest, db: Session = Depends(get_db)) -> TokenOut:
    s = get_settings()
    user = db.scalar(select(User).where(func.lower(User.username) == body.username.lower()))
    now = datetime.now(UTC)
    locked = user is not None and user.locked_until is not None and _aware(user.locked_until) > now
    ok = verify_password(body.password, user.password_hash if user else None)  # always runs: constant timing
    if user is not None and ok and not locked and user.pending_approval:
        # Only someone who knows the password learns this.
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is waiting for an administrator's approval")
    if user is None or not user.is_active or locked or not ok:
        if user is not None and not locked and not ok:
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= s.login_max_failures:
                user.locked_until = now + timedelta(minutes=s.lockout_minutes)
                user.failed_logins = 0
                audit.record(db, None, "user.locked", "user", user.id, minutes=s.lockout_minutes)
            db.commit()
        if locked:
            raise HTTPException(status.HTTP_423_LOCKED,
                                "Account temporarily locked after repeated failed sign-ins; try again later")
        # Same message for unknown user and wrong password.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    # The form never grants anything: the stored role decides, and a mismatch is only told after the right password.
    if body.login_as and (body.login_as == "admin") != (user.role.name == "admin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This is an admin account. Choose Admin to sign in."
                            if user.role.name == "admin" else "This account is not an admin. Choose User to sign in.")
    if user.totp_secret:
        return TokenOut(mfa_required=True, mfa_token=create_mfa_token(user.id))
    return _issue(db, user)


@router.post("/login/mfa", response_model=TokenOut, dependencies=[Depends(limiter("login-mfa", 10, 60))])
def login_mfa(body: MfaLoginRequest, db: Session = Depends(get_db)) -> TokenOut:
    try:
        user = db.get(User, decode_mfa_token(body.mfa_token))
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign-in step expired; enter your password again")
    if user is None or not user.is_active or not user.totp_secret:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid authentication code")
    if user.locked_until is not None and _aware(user.locked_until) > datetime.now(UTC):
        raise HTTPException(status.HTTP_423_LOCKED, "Account temporarily locked after repeated failed sign-ins; try again later")
    if not verify_totp(user.totp_secret, body.code):
        # Wrong codes count toward the same lockout as wrong passwords, so codes cannot be brute-forced.
        s = get_settings()
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= s.login_max_failures:
            user.locked_until = datetime.now(UTC) + timedelta(minutes=s.lockout_minutes)
            user.failed_logins = 0
            audit.record(db, None, "user.locked", "user", user.id, minutes=s.lockout_minutes, step="mfa")
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid authentication code")
    return _issue(db, user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return user_out(user)


@router.post("/password", dependencies=[Depends(limiter("password", 10, 60))])
def change_password(body: PasswordChange, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    if body.current_password == body.new_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "New password must differ from the current one")
    user.password_hash = hash_password(body.new_password)
    user.token_version = (user.token_version or 0) + 1  # sign out other sessions
    audit.record(db, user, "user.password_changed", "user", user.id)
    db.commit()
    return {"access_token": create_access_token(user.id, user.role.name, user.token_version)}


@router.post("/mfa/setup")
def mfa_setup(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    """Start enrolment: returns a secret to add to an authenticator app. Not active until confirmed."""
    user.totp_pending = new_totp_secret()
    db.commit()
    return {"secret": user.totp_pending, "otpauth_uri": totp_uri(user.totp_pending, user.username)}


@router.post("/mfa/confirm")
def mfa_confirm(body: TotpCode, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    if not user.totp_pending or not verify_totp(user.totp_pending, body.code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Code does not match; check the authenticator app's clock")
    user.totp_secret, user.totp_pending = user.totp_pending, None
    audit.record(db, user, "user.mfa_enabled", "user", user.id)
    db.commit()
    return {"mfa_enabled": True}


@router.post("/mfa/disable")
def mfa_disable(body: TotpCode, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    if not user.totp_secret or not verify_totp(user.totp_secret, body.code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid authentication code")
    user.totp_secret = None
    audit.record(db, user, "user.mfa_disabled", "user", user.id)
    db.commit()
    return {"mfa_enabled": False}
