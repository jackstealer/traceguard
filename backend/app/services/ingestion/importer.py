"""Write validated records to the database. Callers own the transaction (commit/rollback),
so a failure part-way leaves nothing behind."""
from datetime import datetime

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.models import (
    Account, Customer, Dataset, Device, EntityRelationship, Merchant, Transaction,
)

CHUNK = 5000


def _ensure(db: Session, model, dataset_id: int, external_ids: set[str], defaults=None,
            cache: dict | None = None) -> dict[str, int]:
    """Return external_id -> id for the given IDs, inserting the ones that don't exist.
    A cache dict (one per import) avoids re-reading the whole table for every chunk."""
    if cache is not None and model in cache:
        existing = cache[model]
    else:
        existing = dict(db.execute(
            select(model.external_id, model.id).where(model.dataset_id == dataset_id)).all())
        if cache is not None:
            cache[model] = existing
    new = sorted(i for i in external_ids if i not in existing)
    for start in range(0, len(new), CHUNK):
        rows = [{"dataset_id": dataset_id, "external_id": e, **(defaults or {})} for e in new[start:start + CHUNK]]
        for ext, pk in db.execute(insert(model).returning(model.external_id, model.id), rows):
            existing[ext] = pk
    return existing


def _link(db: Session, dataset_id: int, rel_type: str, src_type: str, tgt_type: str,
          pairs: dict[tuple[int, int], tuple[datetime | None, datetime | None]]) -> int:
    """Upsert relationship edges, widening first/last seen for ones that already exist."""
    if not pairs:
        return 0
    existing = {(r.source_id, r.target_id): r for r in db.scalars(select(EntityRelationship).where(
        EntityRelationship.dataset_id == dataset_id, EntityRelationship.relationship_type == rel_type))}
    new_rows = []
    for (s, t), (first, last) in pairs.items():
        if (s, t) in existing:
            r = existing[(s, t)]
            if first and (r.first_seen is None or first < r.first_seen):
                r.first_seen = first
            if last and (r.last_seen is None or last > r.last_seen):
                r.last_seen = last
        else:
            new_rows.append({"dataset_id": dataset_id, "relationship_type": rel_type, "source_type": src_type,
                             "source_id": s, "target_type": tgt_type, "target_id": t,
                             "first_seen": first, "last_seen": last, "meta": {}})
    if new_rows:
        db.execute(insert(EntityRelationship), new_rows)
    return len(new_rows)


def import_accounts(db: Session, dataset: Dataset, records: list[dict], cache: dict | None = None,
                    bump: bool = True) -> dict:
    ids = _ensure(db, Account, dataset.id, {r["account"] for r in records}, cache=cache)
    customers = _ensure(db, Customer, dataset.id, {r["customer"] for r in records if r["customer"]}, cache=cache)
    devices = _ensure(db, Device, dataset.id, {r["device"] for r in records if r["device"]}, cache=cache)
    updates = []
    for r in records:
        updates.append({
            "id": ids[r["account"]],
            "customer_id": customers.get(r["customer"]) if r["customer"] else None,
            **{k: r[k] for k in ("account_type", "account_created_at", "institution", "country",
                                 "currency", "account_status")},
        })
    for start in range(0, len(updates), CHUNK):
        db.execute(update(Account), updates[start:start + CHUNK])
    owns = {(customers[r["customer"]], ids[r["account"]]): (r["account_created_at"], None)
            for r in records if r["customer"]}
    uses = {(ids[r["account"]], devices[r["device"]]): (None, None) for r in records if r["device"]}
    rel = _link(db, dataset.id, "OWNS", "customer", "account", owns)
    rel += _link(db, dataset.id, "USES_DEVICE", "account", "device", uses)
    if bump:
        _bump(db, dataset)
    return {"accounts_upserted": len(records), "relationships_added": rel}


def import_transactions(db: Session, dataset: Dataset, records: list[dict], import_job_id: int | None,
                        cache: dict | None = None, bump: bool = True) -> dict:
    """Idempotent: transactions whose source ID already exists in the dataset are skipped.
    For chunked imports pass the same cache dict to every call and bump only on the last one."""
    if cache is not None and "tx_ids" in cache:
        existing_ids = cache["tx_ids"]
    else:
        existing_ids = set(db.scalars(select(Transaction.transaction_id).where(Transaction.dataset_id == dataset.id)))
        if cache is not None:
            cache["tx_ids"] = existing_ids
    fresh = [r for r in records if r["transaction_id"] not in existing_ids]
    existing_ids.update(r["transaction_id"] for r in fresh)

    accounts = _ensure(db, Account, dataset.id, {r["from_account"] for r in fresh} | {r["to_account"] for r in fresh}, cache=cache)
    devices = _ensure(db, Device, dataset.id, {r["device"] for r in fresh if r["device"]}, cache=cache)
    merchants = _ensure(db, Merchant, dataset.id, {r["merchant"] for r in fresh if r["merchant"]}, cache=cache)

    rows, device_seen = [], {}
    for r in fresh:
        src = accounts[r["from_account"]]
        dev = devices.get(r["device"]) if r["device"] else None
        rows.append({
            "dataset_id": dataset.id, "import_job_id": import_job_id,
            "transaction_id": r["transaction_id"], "source_record_id": r["source_record_id"],
            "from_account_id": src, "to_account_id": accounts[r["to_account"]],
            "timestamp": r["timestamp"], "source_timezone": r["source_timezone"],
            "amount": r["amount"], "currency": r["currency"], "transaction_type": r["transaction_type"],
            "channel": r["channel"], "status": r["status"], "device_id": dev,
            "merchant_id": merchants.get(r["merchant"]) if r["merchant"] else None,
            "reference": r["reference"], "meta": r["meta"],
        })
        if dev:
            first, last = device_seen.get((src, dev), (r["timestamp"], r["timestamp"]))
            device_seen[(src, dev)] = (min(first, r["timestamp"]), max(last, r["timestamp"]))
    for start in range(0, len(rows), CHUNK):
        db.execute(insert(Transaction), rows[start:start + CHUNK])
    rel = _link(db, dataset.id, "USES_DEVICE", "account", "device", device_seen)
    if bump:
        _bump(db, dataset)
    return {"inserted": len(rows), "skipped_existing": len(records) - len(fresh), "relationships_added": rel}


def finish(db: Session, dataset: Dataset) -> None:
    """Call once after the last chunk of a chunked import."""
    _bump(db, dataset)


def _bump(db: Session, dataset: Dataset) -> None:
    db.flush()
    dataset.version += 1
    dataset.row_count = db.scalar(select(func.count(Transaction.id)).where(Transaction.dataset_id == dataset.id))
    dataset.status = "ready" if dataset.row_count else "empty"
