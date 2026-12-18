"""Entity resolution: find the same real-world party across datasets.

Deterministic, explainable signals only: the same account identifier, the same customer identifier,
or a shared device identifier. Each match lists its reasons; confidence combines the signals as
1 - prod(1 - c). A match is a lead for an analyst to confirm, not proof that two records are one person."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, Customer, Dataset, Device, EntityRelationship

SIGNALS = {"same_account_id": 0.9, "same_customer_id": 0.85, "shared_device": 0.6}


def _devices(db: Session, account_ids: list[int]) -> dict[int, set[str]]:
    rows = db.execute(select(EntityRelationship.source_id, Device.external_id)
                      .join(Device, Device.id == EntityRelationship.target_id)
                      .where(EntityRelationship.relationship_type == "USES_DEVICE",
                             EntityRelationship.source_type == "account",
                             EntityRelationship.source_id.in_(account_ids))).all()
    out: dict[int, set[str]] = {}
    for acc, dev in rows:
        out.setdefault(acc, set()).add(dev)
    return out


def matches(db: Session, account: Account, visible=None, limit: int = 100) -> dict:
    """visible: optional subquery of dataset ids the caller may see (None = all)."""
    found: dict[int, dict] = {}

    def hit(acc_id: int, signal: str, detail: str) -> None:
        m = found.setdefault(acc_id, {"reasons": [], "signals": set()})
        if signal not in m["signals"]:
            m["signals"].add(signal)
            m["reasons"].append(detail)

    def scoped(stmt, col):
        return stmt if visible is None else stmt.where(col.in_(visible))

    # 1. Same account identifier elsewhere
    for (aid,) in db.execute(scoped(select(Account.id).where(Account.external_id == account.external_id,
                                                             Account.id != account.id), Account.dataset_id)):
        hit(aid, "same_account_id", f"Same account identifier '{account.external_id}'")

    # 2. Same customer identifier (other accounts of the same customer, any dataset)
    cust = db.get(Customer, account.customer_id) if account.customer_id else None
    if cust is not None:
        stmt = (select(Account.id).join(Customer, Customer.id == Account.customer_id)
                .where(Customer.external_id == cust.external_id, Account.id != account.id))
        for (aid,) in db.execute(scoped(stmt, Account.dataset_id)):
            hit(aid, "same_customer_id", f"Same customer identifier '{cust.external_id}'")

    # 3. Shared device identifiers
    my_devices = _devices(db, [account.id]).get(account.id, set())
    if my_devices:
        stmt = (select(EntityRelationship.source_id, Device.external_id)
                .join(Device, Device.id == EntityRelationship.target_id)
                .where(EntityRelationship.relationship_type == "USES_DEVICE", EntityRelationship.source_type == "account",
                       Device.external_id.in_(my_devices), EntityRelationship.source_id != account.id))
        for aid, dev in db.execute(scoped(stmt, Device.dataset_id)).all()[:5000]:
            hit(aid, "shared_device", f"Uses the same device '{dev}'")

    if not found:
        return {"account": account.external_id, "dataset_id": account.dataset_id, "matches": []}
    accs = {a.id: a for a in db.scalars(select(Account).where(Account.id.in_(found)))}
    names = dict(db.execute(select(Dataset.id, Dataset.name).where(Dataset.id.in_({a.dataset_id for a in accs.values()}))).all())
    out = []
    for aid, m in found.items():
        a = accs.get(aid)
        if a is None:
            continue
        miss = 1.0
        for s in m["signals"]:
            miss *= 1 - SIGNALS[s]
        out.append({"account_id": a.id, "account": a.external_id, "dataset_id": a.dataset_id,
                    "dataset": names.get(a.dataset_id), "same_dataset": a.dataset_id == account.dataset_id,
                    "confidence": round(1 - miss, 3), "signals": sorted(m["signals"]), "reasons": m["reasons"]})
    out.sort(key=lambda x: (-x["confidence"], x["dataset_id"], x["account"]))
    return {"account": account.external_id, "dataset_id": account.dataset_id, "matches": out[:limit],
            "truncated": len(out) > limit,
            "note": "Matches are leads based on shared identifiers; confirm identity before acting."}
