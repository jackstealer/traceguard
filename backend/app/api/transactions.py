from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from app.api.deps import get_current_user
from app.core.db import get_db
from app.models import Account, Dataset, DatasetImportJob, Device, Merchant, Transaction, User
from app.repositories.common import get_or_404, iso, page_params
from app.services import access

router = APIRouter(prefix="/api/transactions", tags=["transactions"])
Src, Dst = aliased(Account), aliased(Account)


def tx_out(t: Transaction, src: str, dst: str) -> dict:
    return {"id": t.id, "transaction_id": t.transaction_id, "dataset_id": t.dataset_id,
            "source_record_id": t.source_record_id, "from_account_id": t.from_account_id,
            "from_account": src, "to_account_id": t.to_account_id, "to_account": dst,
            "timestamp": iso(t.timestamp), "source_timezone": t.source_timezone,
            "amount": str(t.amount), "currency": t.currency, "transaction_type": t.transaction_type,
            "channel": t.channel, "status": t.status, "reference": t.reference}


def filtered(dataset_id: int, account: str | None, date_from: datetime | None, date_to: datetime | None,
             min_amount: Decimal | None, max_amount: Decimal | None, currency: str | None,
             channel: str | None, status: str | None, q: str | None):
    stmt = (select(Transaction, Src.external_id, Dst.external_id)
            .join(Src, Src.id == Transaction.from_account_id).join(Dst, Dst.id == Transaction.to_account_id)
            .where(Transaction.dataset_id == dataset_id))
    if account:
        stmt = stmt.where(or_(Src.external_id == account, Dst.external_id == account))
    if date_from:
        stmt = stmt.where(Transaction.timestamp >= date_from)
    if date_to:
        stmt = stmt.where(Transaction.timestamp <= date_to)
    if min_amount is not None:
        stmt = stmt.where(Transaction.amount >= min_amount)
    if max_amount is not None:
        stmt = stmt.where(Transaction.amount <= max_amount)
    if currency:
        stmt = stmt.where(Transaction.currency == currency.upper())
    if channel:
        stmt = stmt.where(Transaction.channel == channel)
    if status:
        stmt = stmt.where(Transaction.status == status)
    if q:
        stmt = stmt.where(Transaction.transaction_id.ilike(f"%{q}%"))
    return stmt


@router.get("")
def list_transactions(
    dataset_id: int, account: str | None = None, date_from: datetime | None = None,
    date_to: datetime | None = None, min_amount: Decimal | None = None, max_amount: Decimal | None = None,
    currency: str | None = None, channel: str | None = None, status: str | None = None,
    q: str | None = Query(default=None, max_length=128),
    sort: Literal["timestamp", "-timestamp", "amount", "-amount"] = "-timestamp",
    page: int = 1, page_size: int = 50,
    db: Session = Depends(get_db), _: User = Depends(get_current_user),
) -> dict:
    get_or_404(db, Dataset, dataset_id)
    stmt = filtered(dataset_id, account, date_from, date_to, min_amount, max_amount, currency, channel, status, q)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    col = Transaction.amount if "amount" in sort else Transaction.timestamp
    stmt = stmt.order_by(col.desc() if sort.startswith("-") else col.asc(), Transaction.id)
    offset, limit = page_params(page, page_size)
    rows = db.execute(stmt.offset(offset).limit(limit)).all()
    facets = {
        "channels": sorted(c for c in db.scalars(select(Transaction.channel).where(
            Transaction.dataset_id == dataset_id).distinct()) if c),
        "currencies": sorted(db.scalars(select(Transaction.currency).where(
            Transaction.dataset_id == dataset_id).distinct())),
        "statuses": sorted(db.scalars(select(Transaction.status).where(
            Transaction.dataset_id == dataset_id).distinct())),
    }
    return {"total": total, "page": page, "page_size": limit, "facets": facets,
            "items": [tx_out(t, s, d) for t, s, d in rows]}


@router.get("/{tx_pk}")
def get_transaction(tx_pk: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    t = get_or_404(db, Transaction, tx_pk, "Transaction")
    access.check(db, user, t.dataset_id, "Transaction")
    src, dst = db.get(Account, t.from_account_id), db.get(Account, t.to_account_id)
    job = db.get(DatasetImportJob, t.import_job_id) if t.import_job_id else None
    dataset = db.get(Dataset, t.dataset_id)
    return {**tx_out(t, src.external_id, dst.external_id), "metadata": t.meta,
            "device": db.get(Device, t.device_id).external_id if t.device_id else None,
            "merchant": db.get(Merchant, t.merchant_id).external_id if t.merchant_id else None,
            "provenance": {"dataset": dataset.name, "dataset_id": dataset.id,
                           "import_job_id": t.import_job_id, "source_file": job.file_name if job else None,
                           "source_file_sha256": job.file_hash if job else None,
                           "source_record_id": t.source_record_id}}
