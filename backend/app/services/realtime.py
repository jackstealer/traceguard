"""Real-time risk scoring of a single transaction against a dataset's history.

Every point added is a named, explained indicator; the score is a triage signal, never a block or
report decision. Uses the cached graph bundle, so a call costs milliseconds once the dataset is loaded."""
from datetime import UTC, datetime, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Alert, WatchlistEntry
from app.services.graph_engine import engine

# Amounts just under these per-currency thresholds can indicate structuring (cash/large-transaction reporting levels).
REPORTING_THRESHOLDS = {"INR": 1_000_000, "USD": 10_000, "EUR": 10_000, "GBP": 10_000, "AUD": 10_000, "CAD": 10_000}


def score(db: Session, dataset_id: int, t: dict) -> dict:
    b = engine.load(db, dataset_id)
    src_ext, dst_ext = t["from_account"], t["to_account"]
    amount = float(t["amount"])
    currency = (t.get("currency") or "").upper() or None
    ts = pd.Timestamp(t.get("timestamp") or datetime.now(UTC))
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    reasons: list[dict] = []

    def add(code: str, points: int, text: str) -> None:
        reasons.append({"indicator": code, "points": points, "explanation": text})

    # 1. Watchlists
    hits = db.execute(select(WatchlistEntry.identifier, WatchlistEntry.list_name).where(
        WatchlistEntry.active.is_(True), WatchlistEntry.identifier.in_([src_ext, dst_ext]))).all()
    for ident, lst in hits:
        side = "sender" if ident == src_ext else "receiver"
        add("watchlist_match", 50, f"The {side} '{ident}' is on watchlist '{lst}'.")

    src, dst = b.pk(src_ext), b.pk(dst_ext)
    tx = b.tx[b.tx.status == "completed"]
    if currency:
        tx_cur = tx[tx.currency == currency]
    else:
        tx_cur = tx

    # 2. Open alerts on either party
    known = [p for p in (src, dst) if p is not None]
    if known:
        for a in db.scalars(select(Alert).where(Alert.dataset_id == dataset_id, ~Alert.status.like("closed%"))):
            involved = set(a.account_ids) | {a.primary_account_id}
            if involved & set(known):
                pts = 35 if a.priority == "high" else 20
                add("open_alert", pts, f"An open {a.priority}-priority alert (#{a.id}: {a.title}) involves this "
                                       f"{'sender' if src in involved else 'receiver'}.")
                break

    # 3. Unknown accounts
    if dst is None:
        add("new_receiver", 10, f"The receiver '{dst_ext}' has never appeared in this dataset.")
    if src is None:
        add("new_sender", 5, f"The sender '{src_ext}' has never appeared in this dataset.")

    if src is not None:
        out = tx_cur[tx_cur.src == src]
        amounts = out.amount.astype(float)
        # 4. Amount anomaly against the sender's own history
        if len(amounts) >= 5:
            mean, std, p99 = amounts.mean(), amounts.std(ddof=0), amounts.quantile(0.99)
            z = (amount - mean) / std if std > 0 else 0.0
            if z >= 3:
                add("amount_anomaly", 20, f"Amount is {z:.1f} standard deviations above this sender's usual "
                                          f"outgoing amount (mean {mean:,.2f}).")
            elif amount > p99:
                add("amount_high_for_sender", 10, f"Amount is above this sender's 99th percentile ({p99:,.2f}).")
        # 5. First payment to this counterparty, and large
        if dst is not None and not ((out.dst == dst).any()) and len(amounts) and amount > 5 * amounts.median():
            add("new_counterparty_large", 10, "First payment from this sender to this receiver, and more than "
                                              "5x the sender's median amount.")
        # 6. Velocity in the previous 24 hours
        recent = out[(out.ts > ts - timedelta(hours=24)) & (out.ts <= ts)]
        span_days = max(1.0, (out.ts.max() - out.ts.min()).total_seconds() / 86400) if len(out) else 1.0
        daily = len(out) / span_days
        if len(recent) >= 5 and len(recent) > 5 * daily:
            add("velocity", 15, f"{len(recent)} outgoing payments in the previous 24 hours against a usual "
                                f"{daily:.1f} per day.")

    # 7. Fan-in to the receiver
    if dst is not None:
        inbound = tx[(tx.dst == dst) & (tx.ts > ts - timedelta(hours=72)) & (tx.ts <= ts)]
        senders = inbound.src.nunique()
        if senders >= 10:
            add("fan_in", 15, f"The receiver got money from {senders} different senders in the previous 72 hours.")

    # 8. Just under a reporting threshold
    limit = REPORTING_THRESHOLDS.get(currency or "")
    if limit and 0.9 * limit <= amount < limit:
        add("near_threshold", 10, f"Amount is within 10% below the {currency} {limit:,} reporting level.")

    total = min(100, sum(r["points"] for r in reasons))
    band = "high" if total >= 60 else "medium" if total >= 30 else "low"
    return {
        "dataset_id": dataset_id, "dataset_version": b.version, "transaction_id": t.get("transaction_id"),
        "risk_score": total, "risk_band": band,
        "recommendation": "review" if band != "low" else "no_action",
        "indicators": sorted(reasons, key=lambda r: -r["points"]),
        "note": "Triage signal only. It is not a decision to block, report or accuse anyone; a person reviews flagged payments.",
        "scored_at": datetime.now(UTC).isoformat(),
    }
