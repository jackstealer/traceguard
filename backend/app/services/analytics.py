"""Dashboard, detection-quality monitor and account intelligence. All figures are computed
from stored records at request time; nothing here is a hard-coded or illustrative value."""
from collections import Counter, defaultdict

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Alert, AnalystFeedback, Dataset, DatasetImportJob, DetectionRun, Investigation, InvestigationAlert,
    SimulationExperiment,
)
from app.services import investigation as inv_svc
from app.services import datasets as ds_svc
from app.services.graph_engine import engine


def _round(d: dict) -> dict:
    return {k: round(float(v), 2) for k, v in d.items()}


def overview(db: Session, dataset_id: int) -> dict:
    d = db.get(Dataset, dataset_id)
    b = engine.load(db, dataset_id)
    m = engine.metrics(b)
    tx = b.tx[b.tx.status == "completed"]
    latest_run = db.scalar(select(DetectionRun).where(DetectionRun.dataset_id == dataset_id, DetectionRun.status == "completed")
                           .order_by(DetectionRun.id.desc()))
    alerts = db.scalars(select(Alert).where(Alert.dataset_id == dataset_id)).all()
    latest_alerts = [a for a in alerts if latest_run and a.detection_run_id == latest_run.id]
    inv_open = db.scalar(select(func.count(Investigation.id)).where(Investigation.dataset_id == dataset_id,
                                                                    Investigation.status != "closed"))
    main_cur = tx.currency.mode().iloc[0] if not tx.empty else None
    daily = tx[tx.currency == main_cur].groupby(tx.ts.dt.tz_convert("Asia/Kolkata").dt.date).agg(
        count=("id", "size"), amount=("amount", "sum")).reset_index().rename(columns={"ts": "date"})
    personal = set(b.accounts.index[~b.accounts.account_type.isin(["merchant", "business"])])
    flows = tx[tx.currency == main_cur].assign(week=tx.ts.dt.tz_convert(None).dt.to_period("W").dt.start_time.dt.date)
    inflow = flows[flows.dst.isin(personal)].groupby("week").amount.sum()
    outflow = flows[flows.src.isin(personal)].groupby("week").amount.sum()
    weeks = sorted(set(inflow.index) | set(outflow.index))
    alert_weeks = Counter(pd.Timestamp(a.first_activity).to_period("W").start_time.date().isoformat()
                          for a in latest_alerts if a.first_activity)
    q = ds_svc.quality(db, d)
    return {
        "dataset": ds_svc.dataset_out(db, d),
        "totals": {"transactions": int(len(b.tx)), "accounts": int(len(b.accounts)),
                   "connected_networks": m["connected_components"], "largest_network": m["largest_component"],
                   "alerts_latest_run": len(latest_alerts), "alerts_all_runs": len(alerts),
                   "unreviewed_alerts": sum(1 for a in latest_alerts if a.status == "new"),
                   "investigations_open": inv_open, "data_quality": q["status"],
                   "overdue_alerts": sum(1 for a in alerts if inv_svc.is_overdue(a))},
        "main_currency": main_cur,
        "daily_volume": [{"date": str(r.date), "count": int(r["count"]), "amount": round(float(r.amount), 2)} for _, r in daily.iterrows()],
        "weekly_flows": [{"week": str(w), "inflow": round(float(inflow.get(w, 0)), 2), "outflow": round(float(outflow.get(w, 0)), 2)} for w in weeks],
        "flow_note": "Inflow/outflow of non-merchant, non-business accounts, completed transactions in the main currency only.",
        "channel_mix": {k or "unknown": int(v) for k, v in tx.channel.fillna("unknown").value_counts().items()},
        "alert_trend": [{"week": k, "alerts": v} for k, v in sorted(alert_weeks.items())],
        "alert_categories": dict(Counter(a.category for a in latest_alerts)),
        "alert_priorities": dict(Counter(a.priority for a in latest_alerts)),
        "network_trend": engine.snapshots(b, "W"),
        "quality": {k: q[k] for k in ("status", "field_completeness", "import_rows_total", "import_rows_rejected", "issues")},
        "latest_run": {"id": latest_run.id, "finished_at": latest_run.finished_at.isoformat() if latest_run and latest_run.finished_at else None}
        if latest_run else None,
    }


def _psi(a: np.ndarray, b: np.ndarray, bins: np.ndarray) -> float:
    pa = np.histogram(a, bins)[0] / max(len(a), 1) + 1e-4
    pb = np.histogram(b, bins)[0] / max(len(b), 1) + 1e-4
    return float(np.sum((pb - pa) * np.log(pb / pa)))


def drift(db: Session, dataset_id: int) -> dict:
    b = engine.load(db, dataset_id)
    tx = b.tx[b.tx.status == "completed"]
    if len(tx) < 200:
        return {"status": "insufficient_data"}
    mid = tx.ts.min() + (tx.ts.max() - tx.ts.min()) / 2
    first, second = tx[tx.ts < mid], tx[tx.ts >= mid]
    la, lb = np.log1p(first.amount.values), np.log1p(second.amount.values)
    bins = np.quantile(np.concatenate([la, lb]), np.linspace(0, 1, 11))
    bins[0], bins[-1] = -np.inf, np.inf
    amount_psi = _psi(la, lb, np.unique(bins))
    ch_a = first.channel.fillna("unknown").value_counts(normalize=True)
    ch_b = second.channel.fillna("unknown").value_counts(normalize=True)
    keys = set(ch_a.index) | set(ch_b.index)
    channel_psi = float(sum((ch_b.get(k, 0) + 1e-4 - ch_a.get(k, 0) - 1e-4) * np.log((ch_b.get(k, 0) + 1e-4) / (ch_a.get(k, 0) + 1e-4)) for k in keys))
    level = lambda v: "stable" if v < 0.1 else "moderate shift" if v < 0.25 else "significant shift"  # noqa: E731
    return {"status": "ok", "split_at": mid.isoformat(),
            "features": [{"feature": "log(amount)", "psi": round(amount_psi, 4), "level": level(amount_psi)},
                         {"feature": "channel mix", "psi": round(channel_psi, 4), "level": level(channel_psi)}],
            "warning": ("Distribution shift detected between the first and second half of the dataset." if max(amount_psi, channel_psi) >= 0.1 else None),
            "note": "PSI measures change in input data. A shift is not evidence that detection quality has deteriorated; "
                    "it means rule thresholds and baselines may deserve review."}


def quality_monitor(db: Session, dataset_id: int | None, visible=None) -> dict:
    """visible: optional subquery of dataset ids the caller may see (None = all)."""
    vis = lambda col: [col.in_(visible)] if visible is not None else []  # noqa: E731
    stmt = select(Alert).where(*vis(Alert.dataset_id))
    if dataset_id:
        stmt = stmt.where(Alert.dataset_id == dataset_id)
    alerts = db.scalars(stmt).all()
    ids = [a.id for a in alerts]
    feedback = db.scalars(select(AnalystFeedback).where(AnalystFeedback.alert_id.in_(ids))).all() if ids else []
    fb_by_alert = defaultdict(list)
    for f in feedback:
        fb_by_alert[f.alert_id].append(f.feedback)
    per_rule = defaultdict(lambda: {"alerts": 0, "feedback": 0, "false_positive": 0, "low_completeness": 0})
    for a in alerts:
        for r in {r["rule_key"] for r in a.triggered_rules}:
            s = per_rule[r]
            s["alerts"] += 1
            s["feedback"] += len(fb_by_alert[a.id])
            s["false_positive"] += fb_by_alert[a.id].count("false_positive")
            s["low_completeness"] += a.completeness_score < 60
    runs = db.scalars(select(DetectionRun).where(DetectionRun.status == "completed", *vis(DetectionRun.dataset_id), *( [DetectionRun.dataset_id == dataset_id] if dataset_id else []))).all()
    latest_by_ds = {}
    for r in runs:
        latest_by_ds[r.dataset_id] = max(latest_by_ds.get(r.dataset_id, 0), r.id)
    latest_ids = set(latest_by_ds.values())
    latest_alerts = [a for a in alerts if a.detection_run_id in latest_ids]
    total_latest = max(len(latest_alerts), 1)
    for r, s in per_rule.items():
        s["fp_rate"] = round(s["false_positive"] / s["feedback"], 3) if s["feedback"] else None
        share = sum(1 for a in latest_alerts if r in {x["rule_key"] for x in a.triggered_rules}) / total_latest
        s["share_of_latest_alerts"] = round(share, 3)
        s["noisy"] = bool((s["fp_rate"] or 0) >= 0.5 and s["feedback"] >= 3) or (share >= 0.6 and len(latest_alerts) >= 20)
    primaries = Counter((a.dataset_id, a.primary_account_id) for a in alerts)
    runs_per_ds = Counter(r.dataset_id for r in runs)
    reviewed = [a for a in alerts if a.first_reviewed_at]
    closed = [a for a in alerts if a.closed_at]
    hours = lambda xs, attr: round(float(np.mean([(getattr(a, attr) - a.created_at).total_seconds() / 3600 for a in xs])), 2) if xs else None  # noqa: E731
    per_dataset = defaultdict(lambda: {"alerts": 0, "open": 0})
    for a in alerts:
        per_dataset[a.dataset_id]["alerts"] += 1
        per_dataset[a.dataset_id]["open"] += not a.status.startswith("closed")
    names = dict(db.execute(select(Dataset.id, Dataset.name)).all())
    jobs = db.scalars(select(DatasetImportJob).where(DatasetImportJob.status == "imported", *vis(DatasetImportJob.dataset_id), *([DatasetImportJob.dataset_id == dataset_id] if dataset_id else []))
                      .order_by(DatasetImportJob.id)).all()
    exps = db.scalars(select(SimulationExperiment).where(*vis(SimulationExperiment.dataset_id), *([SimulationExperiment.dataset_id == dataset_id] if dataset_id else []))).all()
    perf = [{"experiment_id": e.id, "evaluated_at": ev["evaluated_at"], "run_id": ev["detection_run_id"],
             "precision": ev["methods"]["combined_alerts"]["precision"], "recall": ev["methods"]["combined_alerts"]["recall"],
             "pr_auc": ev["methods"]["combined_alerts"]["pr_auc"]} for e in exps for ev in e.evaluations]
    return {
        "alerts_total": len(alerts), "unresolved": sum(1 for a in alerts if not a.status.startswith("closed")),
        "alerts_per_dataset": [{"dataset_id": k, "name": names.get(k), **v, "runs": runs_per_ds.get(k, 0)} for k, v in per_dataset.items()],
        "alerts_per_rule": dict(sorted(per_rule.items(), key=lambda kv: -kv[1]["alerts"])),
        "repeated_alerts": sum(1 for (ds, _), n in primaries.items() if n > 1 and runs_per_ds.get(ds, 0) > 1),
        "repeated_note": "Accounts that were the primary subject of alerts in more than one detection run.",
        "feedback_total": len(feedback), "false_positive_feedback": sum(1 for f in feedback if f.feedback == "false_positive"),
        "false_positive_rate": round(sum(1 for f in feedback if f.feedback == "false_positive") / len(feedback), 3) if feedback else None,
        "average_hours_to_first_review": hours(reviewed, "first_reviewed_at"),
        "average_hours_to_close": hours(closed, "closed_at"),
        "incomplete_evidence_alerts": sum(1 for a in alerts if a.completeness_score < 60),
        "noisy_rules": [k for k, v in per_rule.items() if v["noisy"]],
        "input_quality": [{"job_id": j.id, "dataset_id": j.dataset_id, "file": j.file_name, "imported_at": j.completed_at.isoformat() if j.completed_at else None,
                           "rejected_rate": round(j.rejected_rows / j.total_rows, 4) if j.total_rows else 0.0} for j in jobs],
        "model_performance": perf,
        "drift": drift(db, dataset_id) if dataset_id else None,
    }


def account_profile(db: Session, dataset_id: int, pk: int) -> dict:
    b = engine.load(db, dataset_id)
    if pk not in b.accounts.index:
        raise LookupError("Account not found")
    a = b.accounts.loc[pk]
    all_tx = b.tx[(b.tx.src == pk) | (b.tx.dst == pk)]
    tx = all_tx[all_tx.status == "completed"]
    inc, out = tx[tx.dst == pk], tx[tx.src == pk]
    nm = engine.node_metrics(b)
    community = nm["community"].get(pk)
    comm_size = sum(1 for v in nm["community"].values() if v == community) if community is not None else 0
    und = b.graph.to_undirected(as_view=True)
    import networkx as nx
    comp_size = len(nx.node_connected_component(und, pk)) if pk in und else 1
    cps = pd.concat([inc.src, out.dst])
    top = []
    for cp, n in cps.value_counts().head(10).items():
        sent = out[out.dst == cp].groupby("currency").amount.sum()
        recv = inc[inc.src == cp].groupby("currency").amount.sum()
        top.append({"account_id": int(cp), "account": b.ext(cp), "account_type": b.accounts.at[cp, "account_type"],
                    "transactions": int(n), "sent_by_currency": _round(sent.to_dict()), "received_by_currency": _round(recv.to_dict())})
    days = tx.ts.dt.floor("D").nunique()
    end = b.tx.ts.max()
    cur = tx[tx.ts > end - pd.Timedelta(days=30)]
    prev = tx[(tx.ts <= end - pd.Timedelta(days=30)) & (tx.ts > end - pd.Timedelta(days=120))]

    def period(p: pd.DataFrame, months: float) -> dict:
        pi, po = p[p.dst == pk], p[p.src == pk]
        return {"incoming_count": round(len(pi) / months, 1), "outgoing_count": round(len(po) / months, 1),
                "incoming_amount": _round((pi.groupby("currency").amount.sum() / months).to_dict()),
                "outgoing_amount": _round((po.groupby("currency").amount.sum() / months).to_dict()),
                "counterparties": int(len(set(pi.src) | set(po.dst))),
                "active_days": int(p.ts.dt.floor("D").nunique())}
    current, previous = period(cur, 1), period(prev, 3)
    changes = []
    for key in ("incoming_count", "outgoing_count", "counterparties"):
        before, now = previous[key], current[key]
        if now >= 5 and now > 3 * max(before, 0.5):
            changes.append(f"{key.replace('_', ' ')}: {now} in the last 30 days vs {before} per 30 days before.")
    new_cps = sorted({b.ext(x) for x in (set(cur.src) | set(cur.dst)) - (set(prev.src) | set(prev.dst)) - {pk}})[:30]
    monthly = tx.assign(month=tx.ts.dt.tz_convert(None).dt.to_period("M").astype(str))
    series = [{"month": m, "incoming": int((g.dst == pk).sum()), "outgoing": int((g.src == pk).sum()),
               "amount_in": round(float(g[g.dst == pk].amount.sum()), 2), "amount_out": round(float(g[g.src == pk].amount.sum()), 2)}
              for m, g in monthly.groupby("month")]
    alerts = [al for al in db.scalars(select(Alert).where(Alert.dataset_id == dataset_id)) if al.primary_account_id == pk or pk in al.account_ids]
    inv_ids = sorted(set(db.scalars(select(InvestigationAlert.investigation_id).where(InvestigationAlert.alert_id.in_([x.id for x in alerts]))))) if alerts else []
    devices = b.device_links[b.device_links.account_id == pk]
    missing = [label for label, v in (("account type", a.account_type), ("account opening date", a.account_created_at),
                                      ("customer ID", a.customer_id), ("institution", a.institution), ("country", a.country)) if v is None or (isinstance(v, float) and np.isnan(v))]
    return {
        "identity": {"account_id": pk, "external_id": a.external_id, "customer_id": None if pd.isna(a.customer_id) else int(a.customer_id),
                     "account_type": a.account_type, "account_created_at": None if pd.isna(a.account_created_at) else pd.Timestamp(a.account_created_at).isoformat(),
                     "institution": a.institution, "country": a.country, "currency": a.currency, "dataset_id": dataset_id},
        "financial": {"incoming_by_currency": _round(inc.groupby("currency").amount.sum().to_dict()),
                      "outgoing_by_currency": _round(out.groupby("currency").amount.sum().to_dict()),
                      "average_by_currency": _round(tx.groupby("currency").amount.mean().to_dict()),
                      "transaction_count": int(len(tx)), "non_completed_count": int(len(all_tx) - len(tx)),
                      "status_counts": {k: int(v) for k, v in all_tx.status.value_counts().items()},
                      "active_days": int(days), "per_active_day": round(len(tx) / days, 2) if days else 0,
                      "first_activity": tx.ts.min().isoformat() if len(tx) else None,
                      "last_activity": tx.ts.max().isoformat() if len(tx) else None,
                      "currency_note": "Amounts are reported per currency; no currency conversion is applied."},
        "top_counterparties": top,
        "network": {"unique_counterparties": int(cps.nunique()), "in_degree": int(b.graph.in_degree(pk)) if pk in b.graph else 0,
                    "out_degree": int(b.graph.out_degree(pk)) if pk in b.graph else 0,
                    "degree_centrality": round(nm["degree"].get(pk, 0), 5), "betweenness": round(nm["betweenness"].get(pk, 0), 5),
                    "community_id": community, "community_size": comm_size, "component_size": comp_size,
                    "devices": [{"device": r.device, "shared_with": int((b.device_links.device_id == r.device_id).sum()) - 1} for r in devices.itertuples()],
                    "position_note": "Centrality describes structural position only and is not an indicator of wrongdoing."},
        "relationship_timeline": engine.account_relationship_timeline(b, pk)[:200],
        "history": {"previous_window": "90 days before the last 30 days (per-30-day averages)", "current_window": "last 30 days of the dataset",
                    "previous": previous, "current": current, "notable_changes": changes, "new_counterparties": new_cps,
                    "monthly": series,
                    "note": "Changes are statistical deviations from the account's own history, not verified wrongdoing."},
        "alerts": [{"id": x.id, "title": x.title, "status": x.status, "priority": x.priority, "run_id": x.detection_run_id} for x in alerts],
        "investigation_ids": inv_ids,
        "missing_fields": missing,
    }
