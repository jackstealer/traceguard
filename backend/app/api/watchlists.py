"""Screening lists (sanctions, internal blocklists, law-enforcement requests). Matches are checked on
every detection run and become high-priority alerts with evidence."""
import csv
import io

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.core.db import get_db
from app.models import User, WatchlistEntry
from app.repositories.common import get_or_404, iso
from app.services import audit

router = APIRouter(prefix="/api/watchlists", tags=["watchlists"])
MAX_ENTRIES_PER_UPLOAD = 100_000


class EntryIn(BaseModel):
    list_name: str = Field(min_length=1, max_length=100)
    identifier: str = Field(min_length=1, max_length=255)
    reason: str = Field(default="", max_length=2000)


class EntryPatch(BaseModel):
    active: bool | None = None
    reason: str | None = Field(default=None, max_length=2000)


def entry_out(e: WatchlistEntry) -> dict:
    return {"id": e.id, "list_name": e.list_name, "identifier": e.identifier, "reason": e.reason,
            "active": e.active, "created_at": iso(e.created_at)}


@router.get("")
def list_entries(list_name: str | None = None, q: str | None = None, db: Session = Depends(get_db),
                 _: User = Depends(require_role("reviewer"))) -> dict:
    stmt = select(WatchlistEntry).order_by(WatchlistEntry.list_name, WatchlistEntry.identifier)
    if list_name:
        stmt = stmt.where(WatchlistEntry.list_name == list_name)
    if q:
        stmt = stmt.where(WatchlistEntry.identifier.ilike(f"%{q[:100]}%"))
    rows = db.scalars(stmt.limit(1000)).all()
    lists = sorted(set(db.scalars(select(WatchlistEntry.list_name).distinct())))
    return {"lists": lists, "items": [entry_out(e) for e in rows]}


@router.post("", status_code=status.HTTP_201_CREATED)
def add_entry(body: EntryIn, db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> dict:
    ident = body.identifier.strip()
    if db.scalar(select(WatchlistEntry).where(WatchlistEntry.list_name == body.list_name,
                                              WatchlistEntry.identifier == ident)):
        raise HTTPException(409, "This identifier is already on that list")
    e = WatchlistEntry(list_name=body.list_name.strip(), identifier=ident, reason=body.reason, created_by=user.id)
    db.add(e)
    db.flush()
    audit.record(db, user, "watchlist.entry_added", "watchlist_entry", e.id, list_name=e.list_name)
    db.commit()
    return entry_out(e)


@router.post("/upload")
def upload(file: UploadFile = File(...), list_name: str = Form(..., min_length=1, max_length=100),
           db: Session = Depends(get_db), user: User = Depends(require_role("investigator"))) -> dict:
    """CSV with an `identifier` column (or a single unnamed column) and an optional `reason` column."""
    raw = file.file.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "Watchlist file exceeds 10 MB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise HTTPException(400, "File is empty")
    header = [h.strip().lower() for h in rows[0]]
    if "identifier" in header:
        idx, ridx, body = header.index("identifier"), (header.index("reason") if "reason" in header else None), rows[1:]
    else:
        idx, ridx, body = 0, None, rows
    existing = set(db.scalars(select(WatchlistEntry.identifier).where(WatchlistEntry.list_name == list_name)))
    added = skipped = 0
    for r in body[:MAX_ENTRIES_PER_UPLOAD]:
        ident = r[idx].strip() if len(r) > idx else ""
        if not ident or len(ident) > 255 or ident in existing:
            skipped += 1
            continue
        existing.add(ident)
        db.add(WatchlistEntry(list_name=list_name, identifier=ident,
                              reason=(r[ridx].strip()[:2000] if ridx is not None and len(r) > ridx else ""),
                              created_by=user.id))
        added += 1
    audit.record(db, user, "watchlist.uploaded", "watchlist", list_name, added=added, skipped=skipped,
                 file=(file.filename or "")[:255])
    db.commit()
    return {"list_name": list_name, "added": added, "skipped": skipped,
            "truncated": len(body) > MAX_ENTRIES_PER_UPLOAD}


@router.patch("/{entry_id}")
def update_entry(entry_id: int, body: EntryPatch, db: Session = Depends(get_db),
                 user: User = Depends(require_role("investigator"))) -> dict:
    e = get_or_404(db, WatchlistEntry, entry_id, "Watchlist entry")
    if body.active is not None:
        e.active = body.active
    if body.reason is not None:
        e.reason = body.reason
    audit.record(db, user, "watchlist.entry_updated", "watchlist_entry", e.id, active=e.active)
    db.commit()
    return entry_out(e)


@router.delete("/{entry_id}")
def delete_entry(entry_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))) -> dict:
    e = get_or_404(db, WatchlistEntry, entry_id, "Watchlist entry")
    audit.record(db, user, "watchlist.entry_deleted", "watchlist_entry", e.id, list_name=e.list_name,
                 identifier=e.identifier)
    db.delete(e)
    db.commit()
    return {"deleted": entry_id}
