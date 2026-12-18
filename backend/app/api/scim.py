"""SCIM 2.0 provisioning (RFC 7643 / 7644) so a company directory (Okta, Microsoft Entra ID, OneLogin, ...)
creates, updates and deactivates TraceGuard users and keeps team membership in step.

Base URL: https://<host>/api/scim/v2. Authenticate with ``Authorization: Bearer <API key>`` where the
key was created under Settings > API keys with the ``scim`` scope.

* Users map to TraceGuard users. ``active: false`` deactivates the account and ends its sessions.
  DELETE does the same and hides the user from SCIM (404 afterwards); the account is kept for the audit
  trail and is restored if the directory creates the same userName again. Roles may be set through ``roles[].value`` (viewer,
  reviewer, investigator) but never ``admin``: admin rights are granted inside TraceGuard only.
* Groups map to teams (which control dataset visibility). Deleting a group that still owns datasets
  is refused, as it is in the app, because its datasets would become visible to everyone.
"""
import hashlib
import json
import re
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.integrations import _hash
from app.core.db import get_db
from app.core.ratelimit import check as rate_check
from app.core.security import hash_password
from app.core.config import get_settings
from app.models import ApiKey, Dataset, Role, Team, TeamMember, User
from app.repositories.common import iso
from app.services import audit

router = APIRouter(prefix="/api/scim/v2", tags=["scim"])
MEDIA = "application/scim+json"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
BULK_REQUEST = "urn:ietf:params:scim:api:messages:2.0:BulkRequest"
BULK_RESPONSE = "urn:ietf:params:scim:api:messages:2.0:BulkResponse"
MAX_BULK_OPS, MAX_BULK_BYTES = 100, 1024 * 1024
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
SCIM_ROLES = ("viewer", "reviewer", "investigator")
MAX_COUNT = 200


class ScimError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str | None = None):
        self.status, self.detail, self.scim_type = status, detail, scim_type


def scim_error_response(exc: ScimError) -> JSONResponse:
    body = {"schemas": [ERROR_SCHEMA], "status": str(exc.status), "detail": exc.detail}
    if exc.scim_type:
        body["scimType"] = exc.scim_type
    headers = {"WWW-Authenticate": 'Bearer realm="scim"'} if exc.status == 401 else None
    return JSONResponse(body, status_code=exc.status, media_type=MEDIA, headers=headers)


def _out(body: dict, status: int = 200) -> JSONResponse:
    version = (body.get("meta") or {}).get("version")
    return JSONResponse(body, status_code=status, media_type=MEDIA, headers={"ETag": version} if version else None)


def _versioned(d: dict) -> dict:
    """Weak ETag from the resource's content (RFC 7644 section 3.14)."""
    digest = hashlib.sha256(json.dumps({k: v for k, v in d.items() if k != "meta"}, sort_keys=True).encode()).hexdigest()
    d["meta"]["version"] = f'W/"{digest[:20]}"'
    return d


def _if_match(request: Request, current: dict) -> None:
    want = request.headers.get("if-match")
    if want and want.strip() != "*" and current["meta"]["version"] not in [w.strip() for w in want.split(",")]:
        raise ScimError(412, "The resource changed since it was read (If-Match does not match the current version)")


def _not_modified(request: Request, current: dict) -> Response | None:
    if request.headers.get("if-none-match") == current["meta"]["version"]:
        return Response(status_code=304, headers={"ETag": current["meta"]["version"]})
    return None


def scim_key(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> ApiKey:
    token = authorization[7:].strip() if authorization[:7].lower() == "bearer " else ""
    k = db.scalar(select(ApiKey).where(ApiKey.key_hash == _hash(token))) if token else None
    if k is None or k.revoked_at is not None or "scim" not in (k.scopes or []):
        raise ScimError(401, "A valid API key with the 'scim' scope is required")
    rate_check(f"scim:{k.id}", 1200, 60)
    k.last_used_at = datetime.now(UTC)
    return k


async def _body(request: Request) -> dict:
    try:
        data = json.loads(await request.body() or b"{}")
    except ValueError as e:
        raise ScimError(400, "Body is not valid JSON", "invalidSyntax") from e
    if not isinstance(data, dict):
        raise ScimError(400, "Body must be a JSON object", "invalidSyntax")
    return data


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/") + router.prefix


def _bool(v) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() == "true"  # Entra sends "False" as a string


def _id(raw: str) -> int:
    if not raw.isdigit():
        raise ScimError(404, "Resource not found")
    return int(raw)


# ---------------------------------------------------------------- filters and paging
FILTER = re.compile(r'^\s*([A-Za-z.]+)\s+eq\s+"((?:[^"\\]|\\.)*)"\s*$', re.I)


def _filter(expr: str | None, allowed: dict) -> tuple | None:
    if not expr:
        return None
    m = FILTER.match(expr)
    if not m or m.group(1).lower() not in allowed:
        raise ScimError(400, f"Only these filters are supported: {', '.join(k + ' eq' for k in allowed)}", "invalidFilter")
    return allowed[m.group(1).lower()], m.group(2).replace('\\"', '"')


def _page(db: Session, stmt, request: Request, render) -> JSONResponse:
    try:
        start = max(int(request.query_params.get("startIndex", 1)), 1)
        count = min(max(int(request.query_params.get("count", 100)), 0), MAX_COUNT)
    except ValueError as e:
        raise ScimError(400, "startIndex and count must be integers", "invalidValue") from e
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.scalars(stmt.offset(start - 1).limit(count)).all() if count else []
    return _out({"schemas": [LIST_SCHEMA], "totalResults": total, "startIndex": start, "itemsPerPage": len(rows),
                 "Resources": [render(r) for r in rows]})


# ---------------------------------------------------------------- users
def user_resource(u: User, base: str) -> dict:
    d = {"schemas": [USER_SCHEMA], "id": str(u.id), "userName": u.username, "displayName": u.username,
         "active": bool(u.is_active),
         "groups": [{"value": str(t.id), "display": t.name, "$ref": f"{base}/Groups/{t.id}"} for t in u.teams],
         "meta": {"resourceType": "User", "created": iso(u.created_at), "location": f"{base}/Users/{u.id}"}}
    # roles are accepted on write but not echoed: Okta's app profile stores them as a string array and fails the whole
    # assignment on the RFC complex form, and TraceGuard's role is shown in its own admin screens.
    if u.email:
        d["emails"] = [{"value": u.email, "type": "work", "primary": True}]
    if u.scim_external_id:
        d["externalId"] = u.scim_external_id
    return _versioned(d)


def _email(data: dict) -> str | None:
    emails = data.get("emails") or []
    pick = next((e for e in emails if isinstance(e, dict) and e.get("primary")), emails[0] if emails else None)
    return (pick.get("value") if isinstance(pick, dict) else None) or None


def _role(db: Session, data) -> Role | None:
    roles = data if isinstance(data, list) else [data]
    for r in roles:
        name = (r.get("value") if isinstance(r, dict) else str(r or "")).strip().lower()
        if not name:
            continue
        if name not in SCIM_ROLES:
            raise ScimError(400, f"Role must be one of {', '.join(SCIM_ROLES)}; admin is granted inside TraceGuard",
                            "invalidValue")
        return db.scalar(select(Role).where(Role.name == name))
    return None


def _last_admin(db: Session, u: User) -> bool:
    if u.role.name != "admin" or not u.is_active:
        return False
    return db.scalar(select(func.count(User.id)).join(Role).where(Role.name == "admin", User.is_active.is_(True))) <= 1


def _set_active(db: Session, u: User, active: bool) -> None:
    if active == u.is_active:
        return
    if not active:
        if _last_admin(db, u):
            raise ScimError(400, "Cannot deactivate the last active admin", "mutability")
        u.token_version = (u.token_version or 0) + 1  # ends its sessions at once
    u.is_active = active


def _username(v) -> str:
    name = str(v or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.@+-]{3,64}", name):
        raise ScimError(400, "userName must be 3-64 characters: letters, digits and _ . @ + -", "invalidValue")
    return name


def _apply_user(db: Session, u: User, attrs: dict) -> None:
    """Set the attributes TraceGuard stores; others (name, title, phone numbers, ...) are accepted and ignored."""
    for key, v in attrs.items():
        k = key.lower()
        if k == "username":
            u.username = _username(v)
        elif k == "externalid":
            u.scim_external_id = str(v) if v else None
        elif k == "active":
            _set_active(db, u, _bool(v))
        elif k == "emails":
            u.email = _email({"emails": v if isinstance(v, list) else [v]})
        elif k.startswith("emails[") and k.endswith("].value") or k == "emails.value":
            u.email = str(v) if v else None
        elif k == "roles":
            if (role := _role(db, v)) is not None and role.id != u.role_id:
                if _last_admin(db, u):
                    raise ScimError(400, "Cannot change the role of the last active admin", "mutability")
                u.role = role


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise ScimError(409, "userName, externalId or displayName is already in use", "uniqueness") from e


def _load_user(db: Session, user_id: str) -> User:
    u = db.get(User, _id(user_id))
    if u is None or u.scim_deleted:
        raise ScimError(404, "User not found")
    return u


USER_FILTERS = {"username": User.username, "externalid": User.scim_external_id, "emails.value": User.email,
                "emails": User.email}


@router.get("/Users")
def list_users(request: Request, filter: str | None = None, db: Session = Depends(get_db), _: ApiKey = Depends(scim_key)):
    stmt = select(User).where(User.scim_deleted.is_(False)).order_by(User.id)
    if f := _filter(filter, USER_FILTERS):
        col, value = f
        stmt = stmt.where(func.lower(col) == value.lower()) if col is User.username else stmt.where(col == value)
    base = _base(request)
    return _page(db, stmt, request, lambda u: user_resource(u, base))


@router.get("/Users/{user_id}")
def get_user(user_id: str, request: Request, db: Session = Depends(get_db), _: ApiKey = Depends(scim_key)):
    current = user_resource(_load_user(db, user_id), _base(request))
    return _not_modified(request, current) or _out(current)


@router.post("/Users")
async def create_user(request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    data = await _body(request)
    name = _username(data.get("userName"))
    existing = db.scalar(select(User).where(func.lower(User.username) == name.lower()))
    if existing is not None and existing.scim_deleted:  # the directory re-creates a user it deleted earlier
        existing.scim_deleted = False
        attrs = {k: v for k, v in data.items() if k not in ("schemas", "id", "meta", "groups", "password")}
        attrs.setdefault("active", True)
        _apply_user(db, existing, attrs)
        audit.record(db, None, "user.scim_restored", "user", existing.id, api_key=key.id, username=existing.username)
        _commit(db)
        return _out(user_resource(existing, _base(request)), 201)
    if existing is not None:
        raise ScimError(409, f"User '{name}' already exists", "uniqueness")
    role = _role(db, data.get("roles") or []) or db.scalar(select(Role).where(Role.name == get_settings().oidc_default_role)) \
        or db.scalar(select(Role).where(Role.name == "viewer"))
    if role.name == "admin":
        role = db.scalar(select(Role).where(Role.name == "viewer"))
    u = User(username=name, email=_email(data), role_id=role.id, is_active=_bool(data.get("active", True)),
             scim_external_id=str(data["externalId"]) if data.get("externalId") else None,
             password_hash=hash_password(secrets.token_urlsafe(32)))  # directory users sign in through SSO
    db.add(u)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise ScimError(409, "userName or externalId is already in use", "uniqueness") from e
    audit.record(db, None, "user.scim_created", "user", u.id, api_key=key.id, username=u.username, role=role.name)
    _commit(db)
    db.refresh(u)
    return _out(user_resource(u, _base(request)), 201)


@router.put("/Users/{user_id}")
async def replace_user(user_id: str, request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    u = _load_user(db, user_id)
    _if_match(request, user_resource(u, _base(request)))
    data = await _body(request)
    attrs = {k: v for k, v in data.items() if k not in ("schemas", "id", "meta", "groups", "password")}
    attrs.setdefault("active", True)
    attrs.setdefault("emails", [])
    _apply_user(db, u, attrs)
    audit.record(db, None, "user.scim_updated", "user", u.id, api_key=key.id, fields=sorted(attrs))
    _commit(db)
    return _out(user_resource(u, _base(request)))


def _ops(data: dict) -> list[dict]:
    ops = data.get("Operations")
    if not isinstance(ops, list) or not ops:
        raise ScimError(400, "PatchOp needs a non-empty Operations list", "invalidSyntax")
    for op in ops:
        if not isinstance(op, dict) or str(op.get("op", "")).lower() not in ("add", "replace", "remove"):
            raise ScimError(400, "Each operation needs op add, replace or remove", "invalidSyntax")
    return ops


@router.patch("/Users/{user_id}")
async def patch_user(user_id: str, request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    u = _load_user(db, user_id)
    _if_match(request, user_resource(u, _base(request)))
    changed: list[str] = []
    for op in _ops(await _body(request)):
        kind, path, value = str(op["op"]).lower(), op.get("path"), op.get("value")
        if path:
            attrs = {path: None if kind == "remove" else value}
        elif isinstance(value, dict):
            attrs = value
        else:
            raise ScimError(400, "An operation without a path needs an object value", "noTarget")
        if kind == "remove" and any(k.lower() in ("username", "active") for k in attrs):
            raise ScimError(400, "userName and active cannot be removed", "mutability")
        _apply_user(db, u, attrs)
        changed += list(attrs)
    audit.record(db, None, "user.scim_updated", "user", u.id, api_key=key.id, fields=sorted(set(changed)),
                 active=u.is_active)
    _commit(db)
    return _out(user_resource(u, _base(request)))


@router.delete("/Users/{user_id}", status_code=204)
def delete_user(user_id: str, request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    u = _load_user(db, user_id)
    _if_match(request, user_resource(u, _base(request)))
    _set_active(db, u, False)  # kept, not erased: the audit trail and case history refer to it
    u.scim_deleted, u.scim_external_id = True, None
    db.execute(delete(TeamMember).where(TeamMember.user_id == u.id))
    audit.record(db, None, "user.scim_deactivated", "user", u.id, api_key=key.id)
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- groups (teams)
def _excluded(request: Request) -> set[str]:
    return {a.strip().lower() for a in request.query_params.get("excludedAttributes", "").split(",") if a.strip()}


def _trim(d: dict, excluded: set[str]) -> dict:
    return {k: v for k, v in d.items() if k.lower() not in excluded or k in ("id", "schemas", "meta")}


def group_resource(t: Team, base: str) -> dict:
    d = {"schemas": [GROUP_SCHEMA], "id": str(t.id), "displayName": t.name,
         "members": [{"value": str(m.id), "display": m.username, "$ref": f"{base}/Users/{m.id}"} for m in t.members],
         "meta": {"resourceType": "Group", "created": iso(t.created_at), "location": f"{base}/Groups/{t.id}"}}
    if t.scim_external_id:
        d["externalId"] = t.scim_external_id
    return _versioned(d)


def _member_ids(db: Session, value) -> set[int]:
    items = value if isinstance(value, list) else [value]
    ids = {int(m["value"]) for m in items if isinstance(m, dict) and str(m.get("value", "")).isdigit()}
    found = set(db.scalars(select(User.id).where(User.id.in_(ids or {-1}), User.scim_deleted.is_(False))))
    if missing := ids - found:
        raise ScimError(400, f"Unknown member id(s): {', '.join(map(str, sorted(missing)))}", "invalidValue")
    return found


def _set_members(db: Session, t: Team, ids: set[int]) -> None:
    current = set(db.scalars(select(TeamMember.user_id).where(TeamMember.team_id == t.id)))
    db.execute(delete(TeamMember).where(TeamMember.team_id == t.id, TeamMember.user_id.in_(current - ids or {-1})))
    db.add_all(TeamMember(team_id=t.id, user_id=i) for i in ids - current)


def _team_name(v) -> str:
    name = str(v or "").strip()
    if not 1 <= len(name) <= 100:
        raise ScimError(400, "displayName must be 1-100 characters", "invalidValue")
    return name


def _load_team(db: Session, group_id: str) -> Team:
    t = db.get(Team, _id(group_id))
    if t is None:
        raise ScimError(404, "Group not found")
    return t


def _group_out(db: Session, t: Team, request: Request, status: int = 200) -> JSONResponse:
    db.expire(t)
    db.refresh(t)
    return _out(group_resource(t, _base(request)), status)


GROUP_FILTERS = {"displayname": Team.name, "externalid": Team.scim_external_id}


@router.get("/Groups")
def list_groups(request: Request, filter: str | None = None, db: Session = Depends(get_db), _: ApiKey = Depends(scim_key)):
    stmt = select(Team).order_by(Team.id)
    if f := _filter(filter, GROUP_FILTERS):
        stmt = stmt.where(f[0] == f[1])
    base, excluded = _base(request), _excluded(request)
    return _page(db, stmt, request, lambda t: _trim(group_resource(t, base), excluded))


@router.get("/Groups/{group_id}")
def get_group(group_id: str, request: Request, db: Session = Depends(get_db), _: ApiKey = Depends(scim_key)):
    current = group_resource(_load_team(db, group_id), _base(request))
    return _not_modified(request, current) or _out(_trim(current, _excluded(request)))


@router.post("/Groups")
async def create_group(request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    data = await _body(request)
    name = _team_name(data.get("displayName"))
    if db.scalar(select(Team.id).where(Team.name == name)):
        raise ScimError(409, f"Group '{name}' already exists", "uniqueness")
    t = Team(name=name, scim_external_id=str(data["externalId"]) if data.get("externalId") else None)
    db.add(t)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise ScimError(409, "displayName or externalId is already in use", "uniqueness") from e
    _set_members(db, t, _member_ids(db, data.get("members") or []))
    audit.record(db, None, "team.scim_created", "team", t.id, api_key=key.id, name=t.name)
    _commit(db)
    return _group_out(db, t, request, 201)


@router.put("/Groups/{group_id}")
async def replace_group(group_id: str, request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    t = _load_team(db, group_id)
    _if_match(request, group_resource(t, _base(request)))
    data = await _body(request)
    t.name = _team_name(data.get("displayName", t.name))
    if "externalId" in data:
        t.scim_external_id = str(data["externalId"]) if data["externalId"] else None
    _set_members(db, t, _member_ids(db, data.get("members") or []))
    audit.record(db, None, "team.scim_updated", "team", t.id, api_key=key.id, name=t.name)
    _commit(db)
    return _group_out(db, t, request)


MEMBER_PATH = re.compile(r'^members\[value eq "(\d+)"\]$', re.I)


@router.patch("/Groups/{group_id}")
async def patch_group(group_id: str, request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    t = _load_team(db, group_id)
    _if_match(request, group_resource(t, _base(request)))
    members = set(db.scalars(select(TeamMember.user_id).where(TeamMember.team_id == t.id)))
    for op in _ops(await _body(request)):
        kind, path, value = str(op["op"]).lower(), str(op.get("path") or ""), op.get("value")
        if not path and isinstance(value, dict):  # Entra: {"op": "replace", "value": {"displayName": ...}}
            for k, v in value.items():
                if k.lower() == "displayname":
                    t.name = _team_name(v)
                elif k.lower() == "externalid":
                    t.scim_external_id = str(v) if v else None
                elif k.lower() == "members":
                    members = _member_ids(db, v) if kind == "replace" else members | _member_ids(db, v)
        elif path.lower() == "displayname":
            t.name = _team_name(value)
        elif path.lower() == "externalid":
            t.scim_external_id = None if kind == "remove" else (str(value) if value else None)
        elif path.lower() == "members":
            if kind == "add":
                members |= _member_ids(db, value)
            elif kind == "replace":
                members = _member_ids(db, value or [])
            else:  # remove: listed members, or all of them when no value is given
                members = members - _member_ids(db, value) if value else set()
        elif m := MEMBER_PATH.match(path):
            if kind != "remove":
                raise ScimError(400, "Only remove is supported on a single member", "invalidPath")
            members.discard(int(m.group(1)))
        else:
            raise ScimError(400, f"Unsupported path '{path}'", "invalidPath")
    _set_members(db, t, members)
    audit.record(db, None, "team.scim_updated", "team", t.id, api_key=key.id, name=t.name, members=len(members))
    _commit(db)
    return _group_out(db, t, request)


@router.delete("/Groups/{group_id}", status_code=204)
def delete_group(group_id: str, request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    t = _load_team(db, group_id)
    _if_match(request, group_resource(t, _base(request)))
    if db.scalar(select(func.count()).select_from(Dataset).where(Dataset.team_id == t.id)):
        raise ScimError(409, "This group owns datasets; move them in TraceGuard first so they are not exposed to all users",
                        "mutability")
    audit.record(db, None, "team.scim_deleted", "team", t.id, api_key=key.id, name=t.name)
    db.delete(t)
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- bulk (RFC 7644 section 3.7)
ROUTES = [(re.compile(r"^/Users$"), {"POST": create_user}), (re.compile(r"^/Groups$"), {"POST": create_group}),
          (re.compile(r"^/Users/([^/]+)$"), {"PUT": replace_user, "PATCH": patch_user, "DELETE": delete_user}),
          (re.compile(r"^/Groups/([^/]+)$"), {"PUT": replace_group, "PATCH": patch_group, "DELETE": delete_group})]


def _sub_request(request: Request, method: str, path: str, data, version: str | None) -> Request:
    body = json.dumps(data).encode() if data is not None else b""
    headers = [(b"content-type", MEDIA.encode())] + ([(b"if-match", version.encode())] if version else [])
    scope = {**request.scope, "method": method, "path": router.prefix + path, "headers": headers, "query_string": b""}

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}
    return Request(scope, receive)


@router.post("/Bulk")
async def bulk(request: Request, db: Session = Depends(get_db), key: ApiKey = Depends(scim_key)):
    raw = await request.body()
    if len(raw) > MAX_BULK_BYTES:
        raise ScimError(413, f"Bulk payload is larger than {MAX_BULK_BYTES} bytes", "tooLarge")
    data = await _body(request)
    ops = data.get("Operations")
    if not isinstance(ops, list) or not ops:
        raise ScimError(400, "BulkRequest needs a non-empty Operations list", "invalidSyntax")
    if len(ops) > MAX_BULK_OPS:
        raise ScimError(413, f"At most {MAX_BULK_OPS} operations per request", "tooMany")
    fail_on = data.get("failOnErrors")
    ids: dict[str, str] = {}  # bulkId -> created resource id
    results, errors = [], 0

    def resolve(value):
        text = json.dumps(value)
        for bid, rid in ids.items():
            text = text.replace(f"bulkId:{bid}", rid)
        if "bulkId:" in text:
            raise ScimError(409, "Operation refers to a bulkId that has not been created yet", "invalidValue")
        return json.loads(text)

    for op in ops:
        method = str(op.get("method", "")).upper() if isinstance(op, dict) else ""
        bulk_id = op.get("bulkId") if isinstance(op, dict) else None
        entry = {"method": method, **({"bulkId": bulk_id} if bulk_id else {})}
        try:
            path = resolve(str(op.get("path", "")))
            handler, arg = None, None
            for rx, methods in ROUTES:
                if m := rx.match(path):
                    handler, arg = methods.get(method), (m.group(1) if rx.groups else None)
                    break
            if handler is None:
                raise ScimError(400, f"Unsupported operation {method} {path}", "invalidPath")
            if method == "POST" and not bulk_id:
                raise ScimError(400, "POST operations need a bulkId", "invalidValue")
            sub = _sub_request(request, method, path, resolve(op.get("data")) if "data" in op else None, op.get("version"))
            args = (arg, sub) if arg is not None else (sub,)
            res = await handler(*args, db=db, key=key) if method != "DELETE" else handler(*args, db=db, key=key)
            entry["status"] = str(res.status_code)
            if res.status_code != 204:
                body = json.loads(res.body)
                entry["location"] = body["meta"]["location"]
                entry["version"] = body["meta"].get("version")
                if bulk_id:
                    ids[bulk_id] = body["id"]
        except ScimError as e:
            db.rollback()
            errors += 1
            entry["status"] = str(e.status)
            entry["response"] = {"schemas": [ERROR_SCHEMA], "status": str(e.status), "detail": e.detail,
                                 **({"scimType": e.scim_type} if e.scim_type else {})}
        results.append(entry)
        if isinstance(fail_on, int) and fail_on > 0 and errors >= fail_on:
            break
    return _out({"schemas": [BULK_RESPONSE], "Operations": results})


# ---------------------------------------------------------------- discovery
@router.get("/ServiceProviderConfig")
def service_provider_config():
    return _out({
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "documentationUri": "/docs/deployment.md#scim-provisioning",
        "patch": {"supported": True}, "bulk": {"supported": True, "maxOperations": MAX_BULK_OPS, "maxPayloadSize": MAX_BULK_BYTES},
        "filter": {"supported": True, "maxResults": MAX_COUNT}, "changePassword": {"supported": False},
        "sort": {"supported": False}, "etag": {"supported": True},
        "authenticationSchemes": [{"type": "oauthbearertoken", "name": "API key",
                                   "description": "TraceGuard API key with the 'scim' scope, sent as a bearer token",
                                   "primary": True}],
    })


@router.get("/ResourceTypes")
def resource_types(request: Request):
    base = _base(request)
    items = [{"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"], "id": n, "name": n,
              "endpoint": f"/{n}s", "schema": s, "meta": {"resourceType": "ResourceType", "location": f"{base}/ResourceTypes/{n}"}}
             for n, s in (("User", USER_SCHEMA), ("Group", GROUP_SCHEMA))]
    return _out({"schemas": [LIST_SCHEMA], "totalResults": 2, "startIndex": 1, "itemsPerPage": 2, "Resources": items})


def _attr(name, type_="string", **kw):
    return {"name": name, "type": type_, "multiValued": kw.get("multi", False), "required": kw.get("required", False),
            "caseExact": False, "mutability": kw.get("mutability", "readWrite"), "returned": "default",
            "uniqueness": kw.get("uniqueness", "none"), **({"subAttributes": kw["sub"]} if "sub" in kw else {})}


@router.get("/Schemas")
def schemas():
    value = _attr("value")
    user = {"id": USER_SCHEMA, "name": "User", "description": "TraceGuard user",
            "attributes": [_attr("userName", required=True, uniqueness="server"), _attr("displayName", mutability="readOnly"),
                           _attr("active", "boolean"), _attr("emails", "complex", multi=True, sub=[value, _attr("type"), _attr("primary", "boolean")]),
                           _attr("roles", "complex", multi=True, sub=[value, _attr("primary", "boolean")]),
                           _attr("groups", "complex", multi=True, mutability="readOnly", sub=[value, _attr("display")])]}
    group = {"id": GROUP_SCHEMA, "name": "Group", "description": "TraceGuard team (controls dataset visibility)",
             "attributes": [_attr("displayName", required=True, uniqueness="server"),
                            _attr("members", "complex", multi=True, sub=[value, _attr("display")])]}
    for s in (user, group):
        s["schemas"] = ["urn:ietf:params:scim:schemas:core:2.0:Schema"]
        s["meta"] = {"resourceType": "Schema"}
    return _out({"schemas": [LIST_SCHEMA], "totalResults": 2, "startIndex": 1, "itemsPerPage": 2, "Resources": [user, group]})
