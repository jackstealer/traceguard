"""Machine integrations: API keys (admin) and the real-time scoring endpoint they unlock."""
import hashlib
import secrets
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.core.db import get_db
from app.core.ratelimit import check as rate_check
from app.models import ApiKey, Dataset, User
from app.repositories.common import get_or_404, iso
from app.services import audit, realtime

router = APIRouter(prefix="/api", tags=["integrations"])
SCOPES = {"score", "scim"}  # scim: directory provisioning at /api/scim/v2


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    dataset_id: int | None = None  # restrict the key to one dataset (recommended)
    scopes: list[str] = Field(default_factory=lambda: ["score"])


def key_out(k: ApiKey) -> dict:
    return {"id": k.id, "name": k.name, "prefix": k.key_prefix, "scopes": k.scopes, "dataset_id": k.dataset_id,
            "created_at": iso(k.created_at), "last_used_at": iso(k.last_used_at), "revoked_at": iso(k.revoked_at)}


@router.get("/api-keys")
def list_keys(db: Session = Depends(get_db), _: User = Depends(require_role("admin"))) -> list[dict]:
    return [key_out(k) for k in db.scalars(select(ApiKey).order_by(ApiKey.id.desc()))]


@router.post("/api-keys", status_code=status.HTTP_201_CREATED)
def create_key(body: ApiKeyIn, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    if not body.scopes or set(body.scopes) - SCOPES:
        raise HTTPException(400, f"Scopes must be a subset of {sorted(SCOPES)}")
    if body.dataset_id is not None:
        get_or_404(db, Dataset, body.dataset_id)
    raw = "tg_" + secrets.token_urlsafe(32)
    k = ApiKey(name=body.name, key_prefix=raw[:10], key_hash=_hash(raw), scopes=sorted(set(body.scopes)),
               dataset_id=body.dataset_id, created_by=user.id)
    db.add(k)
    db.flush()
    audit.record(db, user, "api_key.created", "api_key", k.id, name=k.name, dataset_id=k.dataset_id, scopes=k.scopes)
    db.commit()
    return {**key_out(k), "key": raw, "warning": "Copy this key now; it is not shown again."}


@router.delete("/api-keys/{key_id}")
def revoke_key(key_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    k = get_or_404(db, ApiKey, key_id, "API key")
    if k.revoked_at is None:
        k.revoked_at = datetime.now(UTC)
        audit.record(db, user, "api_key.revoked", "api_key", k.id, name=k.name)
        db.commit()
    return key_out(k)


def api_key(x_api_key: str = Header(default="", alias="X-API-Key"), db: Session = Depends(get_db)) -> ApiKey:
    k = db.scalar(select(ApiKey).where(ApiKey.key_hash == _hash(x_api_key))) if x_api_key else None
    if k is None or k.revoked_at is not None:
        raise HTTPException(401, "Missing, unknown or revoked API key", headers={"WWW-Authenticate": "ApiKey"})
    rate_check(f"apikey:{k.id}", 600, 60)
    return k


class TxIn(BaseModel):
    transaction_id: str | None = Field(default=None, max_length=128)
    from_account: str = Field(min_length=1, max_length=128)
    to_account: str = Field(min_length=1, max_length=128)
    amount: Decimal = Field(gt=0, lt=Decimal("1e16"))
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    timestamp: datetime | None = None
    channel: str | None = Field(default=None, max_length=32)


class ScoreIn(BaseModel):
    dataset_id: int | None = None  # required unless the key is bound to a dataset
    transaction: TxIn


@router.post("/v1/score")
def score(body: ScoreIn, db: Session = Depends(get_db), key: ApiKey = Depends(api_key)) -> dict:
    """Score one payment in real time. Authenticate with the X-API-Key header (scope 'score')."""
    if "score" not in (key.scopes or []):
        raise HTTPException(403, "This API key lacks the 'score' scope")
    dataset_id = key.dataset_id or body.dataset_id
    if dataset_id is None:
        raise HTTPException(400, "dataset_id is required for keys not bound to a dataset")
    if key.dataset_id is not None and body.dataset_id not in (None, key.dataset_id):
        raise HTTPException(403, "This API key is restricted to another dataset")
    dataset = get_or_404(db, Dataset, dataset_id)
    if not dataset.row_count:
        raise HTTPException(409, "The dataset has no history to score against")
    key.last_used_at = datetime.now(UTC)
    db.commit()
    return realtime.score(db, dataset_id, body.transaction.model_dump(mode="python"))
