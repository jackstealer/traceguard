"""Single sign-on with OpenID Connect (authorization code flow with PKCE).

Flow: /login redirects to the identity provider; /callback verifies the ID token (signature via the
provider's JWKS, issuer, audience, expiry, nonce), finds or creates the user, then hands the browser a
2-minute single-purpose token in the URL fragment, which the SPA exchanges at /exchange for a normal
session token. Local TOTP is not asked for SSO users, because the identity provider enforces MFA. Google is the
exception: personal Google accounts carry no such policy, so users who enrolled in TOTP still enter a code."""
import base64
import hashlib
import json
import re
import secrets
import time
import urllib.parse
import urllib.request

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth import _issue
from app.core.config import get_settings
from app.core.db import get_db
from app.core.ratelimit import first_use, limiter
from app.core.security import create_mfa_token, create_purpose_token, decode_purpose_token, hash_password
from app.models import Role, User
from app.schemas.auth import TokenOut
from app.services import audit

router = APIRouter(prefix="/api/auth/oidc", tags=["auth"])
COOKIE = "tg_oidc"
GOOGLE_ISSUER = "https://accounts.google.com"
_discovery: dict = {}


def _fetch_json(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=10) as r:
        return json.loads(r.read())


def _post_form(url: str, data: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def enabled() -> bool:
    s = get_settings()
    return bool(s.oidc_issuer and s.oidc_client_id and s.oidc_redirect_uri)


def _cached_json(url: str, refresh: bool = False) -> dict:
    hit = _discovery.get(url)
    if hit and hit[0] > time.time() and not refresh:
        return hit[1]
    doc = _fetch_json(url)
    _discovery[url] = (time.time() + 3600, doc)
    return doc


def discovery() -> dict:
    return _cached_json(get_settings().oidc_issuer.rstrip("/") + "/.well-known/openid-configuration")


def _allowed_domains() -> set[str]:
    return {d.strip().lower() for d in get_settings().oidc_allowed_domains.split(",") if d.strip()}


def needs_approval(issuer: str) -> bool:
    """Anyone can hold a Google account, so without a domain list new Google users wait for an admin."""
    return issuer.rstrip("/") == GOOGLE_ISSUER and not _allowed_domains()


def _app_url(path: str) -> str:
    """Front-end URL on the same origin as the redirect URI."""
    u = urllib.parse.urlsplit(get_settings().oidc_redirect_uri)
    return f"{u.scheme}://{u.netloc}{path}"


def _fail(message: str) -> RedirectResponse:
    r = RedirectResponse(_app_url("/#sso_error=" + urllib.parse.quote(message)), status_code=302)
    r.delete_cookie(COOKIE, path="/api/auth/oidc")
    return r


@router.get("/config")
def config() -> dict:
    s = get_settings()
    return {"enabled": enabled(), "label": s.oidc_button_label, "google": s.oidc_issuer.rstrip("/") == GOOGLE_ISSUER,
            "signup": s.oidc_auto_create, "role": s.oidc_default_role, "approval": needs_approval(s.oidc_issuer)}


@router.get("/login", dependencies=[Depends(limiter("oidc-login", 30, 60))])
def login() -> RedirectResponse:
    if not enabled():
        raise HTTPException(404, "Single sign-on is not configured")
    s = get_settings()
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {"response_type": "code", "client_id": s.oidc_client_id, "redirect_uri": s.oidc_redirect_uri,
              "scope": s.oidc_scopes, "state": state, "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    r = RedirectResponse(discovery()["authorization_endpoint"] + "?" + urllib.parse.urlencode(params), status_code=302)
    r.set_cookie(COOKIE, create_purpose_token({"state": state, "nonce": nonce, "cv": verifier}, "oidc_state", 10),
                 max_age=600, httponly=True, samesite="lax", path="/api/auth/oidc",
                 secure=s.oidc_redirect_uri.startswith("https://"))
    return r


def verify_id_token(id_token: str, nonce: str) -> dict:
    s = get_settings()
    meta = discovery()
    header = jwt.get_unverified_header(id_token)
    keys = _cached_json(meta["jwks_uri"]).get("keys", [])
    if not any(k.get("kid") == header.get("kid") for k in keys):  # the provider rotated its keys
        keys = _cached_json(meta["jwks_uri"], refresh=True).get("keys", [])
    match = [k for k in keys if k.get("kid") == header.get("kid")] or (keys if len(keys) == 1 else [])
    if not match:
        raise jwt.InvalidTokenError("signing key not found in the provider's JWKS")
    key = jwt.PyJWK(match[0]).key
    claims = jwt.decode(id_token, key, algorithms=["RS256", "RS384", "RS512", "PS256", "ES256", "ES384"],
                        audience=s.oidc_client_id, issuer=meta.get("issuer", s.oidc_issuer),
                        options={"require": ["exp", "iat", "sub", "aud", "iss"]}, leeway=60)
    if claims.get("nonce") != nonce:
        raise jwt.InvalidTokenError("nonce mismatch")
    return claims


def _username(db: Session, claims: dict) -> str:
    base = claims.get("preferred_username") or (claims.get("email") or "").split("@")[0] or "sso-user"
    base = re.sub(r"[^A-Za-z0-9_.@+-]", "", base)[:56] or "sso-user"
    base = base if len(base) >= 3 else f"{base}-sso"
    name, n = base, 1
    while db.scalar(select(User.id).where(func.lower(User.username) == name.lower())):
        n += 1
        name = f"{base}-{n}"
    return name


def resolve_user(db: Session, claims: dict) -> User:
    s = get_settings()
    issuer, sub = claims["iss"], claims["sub"]
    email = (claims.get("email") or "").lower() or None
    verified = claims.get("email_verified", True) is not False
    domains = _allowed_domains()
    if domains and (not email or email.split("@")[-1] not in domains or not verified):
        raise PermissionError("Your account's email domain is not allowed to sign in here")
    user = db.scalar(select(User).where(User.oidc_issuer == issuer, User.oidc_subject == sub))
    if user is None and email and verified:
        user = db.scalar(select(User).where(func.lower(User.email) == email, User.oidc_subject.is_(None)))
        if user is not None:  # link an existing local account on its verified email
            user.oidc_issuer, user.oidc_subject = issuer, sub
            audit.record(db, user, "user.sso_linked", "user", user.id, issuer=issuer)
    if user is None:
        # The first account must be the admin; an SSO user taking that slot would lock setup for good.
        if db.scalar(select(func.count(User.id))) == 0:
            raise PermissionError("Create the administrator account first")
        if not s.oidc_auto_create:
            raise PermissionError("No TraceGuard account is linked to this identity; ask an administrator")
        role = db.scalar(select(Role).where(Role.name == s.oidc_default_role)) or db.scalar(select(Role).where(Role.name == "viewer"))
        user = User(username=_username(db, claims), email=email, role_id=role.id, is_active=not needs_approval(issuer),
                    password_hash=hash_password(secrets.token_urlsafe(32)), oidc_issuer=issuer, oidc_subject=sub)
        db.add(user)
        try:
            db.flush()
        except IntegrityError:  # a simultaneous first sign-in created the same identity or username
            db.rollback()
            raise PermissionError("Your account is being set up; please sign in again")
        audit.record(db, user, "user.sso_created", "user", user.id, issuer=issuer, role=role.name)
    db.commit()
    if user.pending_approval:
        raise PermissionError("Your account is waiting for an administrator's approval")
    if not user.is_active:
        raise PermissionError("This account is disabled")
    return user


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = "",
             db: Session = Depends(get_db)) -> RedirectResponse:
    if not enabled():
        raise HTTPException(404, "Single sign-on is not configured")
    if error:
        return _fail(error_description or error)
    try:
        st = decode_purpose_token(request.cookies.get(COOKIE, ""), "oidc_state")
    except jwt.PyJWTError:
        return _fail("Sign-in session expired; please try again")
    if not code or not secrets.compare_digest(state, st["state"]):
        return _fail("Sign-in response did not match the request; please try again")
    s = get_settings()
    try:
        tokens = _post_form(discovery()["token_endpoint"], {
            "grant_type": "authorization_code", "code": code, "redirect_uri": s.oidc_redirect_uri,
            "client_id": s.oidc_client_id, "client_secret": s.oidc_client_secret, "code_verifier": st["cv"]})
        claims = verify_id_token(tokens["id_token"], st["nonce"])
    except (OSError, KeyError, ValueError, jwt.PyJWTError):
        return _fail("The identity provider's response could not be verified")
    try:
        user = resolve_user(db, claims)
    except PermissionError as e:
        return _fail(str(e))
    r = RedirectResponse(_app_url("/#sso=" + create_purpose_token({"sub": str(user.id), "jti": secrets.token_hex(16)}, "sso", 2)), status_code=302)
    r.delete_cookie(COOKIE, path="/api/auth/oidc")
    return r


class Exchange(BaseModel):
    token: str


@router.post("/exchange", response_model=TokenOut, dependencies=[Depends(limiter("oidc-exchange", 30, 60))])
def exchange(body: Exchange, db: Session = Depends(get_db)) -> TokenOut:
    try:
        claims = decode_purpose_token(body.token, "sso")
        uid = int(claims["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Sign-in link expired; please sign in again")
    if not first_use("sso-jti:" + str(claims.get("jti", ""))):  # each hand-off token works once
        raise HTTPException(401, "Sign-in link already used; please sign in again")
    user = db.get(User, uid)
    if user is None or not user.is_active:
        raise HTTPException(401, "Account not found or disabled")
    if user.totp_secret and user.oidc_issuer == GOOGLE_ISSUER:
        return TokenOut(mfa_required=True, mfa_token=create_mfa_token(user.id))
    return _issue(db, user)
