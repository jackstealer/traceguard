"""Execute a detection run: snapshot rule versions, evaluate, score, store alerts + evidence."""
import hashlib
import json
import logging
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import pandas as pd
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Alert, AlertEvidence, Dataset, DetectionRule, DetectionRun, ModelVersion, ScoringConfig, Transaction, User,
    WatchlistEntry,
)
from app.services import audit, notify
from app.services.detection import registry
from app.services.detection.rules import FEATURES, RULE_TYPES, DetectionContext, Finding
from app.services.graph_engine import engine
from app.services.scoring.scorer import score_alert

log = logging.getLogger("traceguard.detection")
MAX_TX_EVIDENCE_PER_FINDING = 200
KYC_GAP = "No customer due-diligence, occupation or declared-income information is available in the dataset."


def _render(template: str, observed: dict, params: dict) -> str:
    values = defaultdict(lambda: "?", {**params, **observed})
    return template.format_map(values)


def _context(bundle) -> DetectionContext:
    tx = bundle.tx[bundle.tx.status == "completed"][["id", "transaction_id", "src", "dst", "ts", "amount", "currency", "channel"]]
    return DetectionContext(tx.reset_index(drop=True), bundle.accounts, bundle.device_links)


def _in_scope(f: Finding, scope: dict, tx_ts: dict) -> bool:
    kind = scope.get("type", "full")
    if kind == "date_range":
        if not f.tx_ids:
            return True
        lo = engine.utc(scope["date_from"]) if scope.get("date_from") else None
        hi = engine.utc(scope["date_to"]) if scope.get("date_to") else None
        return any((lo is None or tx_ts[t] >= lo) and (hi is None or tx_ts[t] <= hi) for t in f.tx_ids if t in tx_ts)
    if kind == "accounts":
        target = set(scope["account_ids"])
        return f.primary in target or bool(f.subjects & target)
    return True


def _model_version(db: Session, dataset_id: int, dataset_version: int, params: dict) -> ModelVersion:
    tag = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:8]
    version = f"1.0-ds{dataset_id}v{dataset_version}-{tag}"
    mv = db.scalar(select(ModelVersion).where(ModelVersion.name == "isolation_forest", ModelVersion.version == version))
    if mv is None:
        mv = ModelVersion(name="isolation_forest", version=version, model_type="unsupervised", training_dataset_id=dataset_id,
                          feature_definitions={"features": FEATURES, "unit": "account, completed transactions"},
                          config=params, metrics={},
                          limitations="Refit per dataset version; scores are relative to accounts in the same dataset. "
                                      "Used only as supporting context, never as the sole reason for an alert.")
        db.add(mv)
        db.flush()
    return mv


def create_run(db: Session, dataset_id: int, user: User | None, scope: dict | None = None,
               status: str = "queued") -> DetectionRun:
    """Record a run with the rule and scoring versions it will use. Execution happens in execute_run."""
    rules = [r for r in registry.current_rules(db) if r.enabled]
    scoring = registry.current_scoring(db)
    run = DetectionRun(dataset_id=dataset_id, dataset_version=db.get(Dataset, dataset_id).version,
                       scope=scope or {"type": "full"}, status=status,
                       rule_versions=[{"rule_key": r.rule_key, "version": r.version, "parameters": r.parameters}
                                      for r in rules],
                       scoring_version=scoring.version, triggered_by=user.id if user else None)
    db.add(run)
    db.commit()
    return run


def active_run(db: Session, dataset_id: int) -> DetectionRun | None:
    fail_stale_runs(db, dataset_id)  # a run whose worker died must not block new runs forever
    return db.scalar(select(DetectionRun).where(DetectionRun.dataset_id == dataset_id,
                                                DetectionRun.status.in_(("queued", "running"))))


HEARTBEAT_SECONDS = 15
STALE_RUNNING = timedelta(minutes=2)   # no heartbeat for this long: the worker is gone
STALE_QUEUED = timedelta(minutes=10)   # queued but never picked up (its worker died first)


class _Heartbeat:
    """Touches run.heartbeat_at from a side thread while the run executes, so other workers can tell
    a live run from one whose process died. Failures are ignored: a missed beat is harmless."""

    def __init__(self, run_id: int):
        import threading
        self.run_id, self.stop = run_id, threading.Event()
        self.thread = threading.Thread(target=self._beat, daemon=True)

    def _beat(self) -> None:
        from sqlalchemy import update
        from app.core.db import engine as db_engine
        while not self.stop.wait(HEARTBEAT_SECONDS):
            try:
                with db_engine.begin() as conn:
                    conn.execute(update(DetectionRun).where(DetectionRun.id == self.run_id)
                                 .values(heartbeat_at=datetime.now(UTC)))
            except Exception:
                log.debug("heartbeat skipped for run %s", self.run_id)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()


def execute_run(db: Session, run: DetectionRun, user: User | None) -> DetectionRun:
    """Evaluate the rule versions snapshotted on the run. Marks the run failed (and re-raises) on error."""
    with _Heartbeat(run.id):
        return _execute_run(db, run, user)


def _execute_run(db: Session, run: DetectionRun, user: User | None) -> DetectionRun:
    try:
        run.status, run.heartbeat_at = "running", datetime.now(UTC)
        db.commit()
        rules = [db.scalar(select(DetectionRule).where(DetectionRule.rule_key == v["rule_key"],
                                                       DetectionRule.version == v["version"]))
                 for v in run.rule_versions]
        weights = db.scalar(select(ScoringConfig).where(ScoringConfig.version == run.scoring_version)).weights
        bundle = engine.load(db, run.dataset_id)  # cached graph: no rebuild if the dataset did not change
        run.dataset_version = bundle.version
        stats = _execute(db, run, bundle, [r for r in rules if r is not None], weights, run.scope)
        stats["watchlist_hits"] = _screen_watchlists(db, run, bundle)
        stats["alerts"] = db.scalar(select(func.count(Alert.id)).where(Alert.detection_run_id == run.id))
        run.status, run.stats, run.finished_at = "completed", stats, datetime.now(UTC)
        audit.record(db, user, "detection.run", "detection_run", run.id, dataset_id=run.dataset_id,
                     alerts=stats["alerts"], scope=run.scope)
        db.commit()
    except Exception as e:
        db.rollback()
        run = db.get(DetectionRun, run.id)
        log.exception("detection run failed")
        run.status, run.error, run.finished_at = "failed", f"{type(e).__name__}: {str(e)[:1900]}", datetime.now(UTC)
        db.commit()
        raise
    notify.new_alerts(db, run)
    return run


def run_detection(db: Session, dataset_id: int, user: User | None, scope: dict | None = None) -> DetectionRun:
    """Synchronous create + execute (scripts, simulator, tests)."""
    return execute_run(db, create_run(db, dataset_id, user, scope, status="running"), user)


def run_in_background(run_id: int, user_id: int | None) -> None:
    """Entry point for background execution; uses its own session because the request's is closed."""
    from app.core.db import SessionLocal
    from sqlalchemy import update
    with SessionLocal() as db:
        # Claim the run atomically so two workers can never execute the same one.
        claimed = db.execute(update(DetectionRun).where(DetectionRun.id == run_id, DetectionRun.status == "queued")
                             .values(status="running", heartbeat_at=datetime.now(UTC))).rowcount
        db.commit()
        run = db.get(DetectionRun, run_id)
        if not claimed or run is None:
            return
        try:
            execute_run(db, run, db.get(User, user_id) if user_id else None)
        except Exception:  # already recorded on the run row and logged
            pass


def fail_stale_runs(db: Session, dataset_id: int | None = None) -> int:
    """Mark runs whose worker is gone as failed: running with no heartbeat for STALE_RUNNING, or queued
    for longer than STALE_QUEUED. Safe with several workers: live runs keep beating."""
    from sqlalchemy import and_, or_
    now = datetime.now(UTC)
    stmt = select(DetectionRun).where(or_(
        and_(DetectionRun.status == "running",
             func.coalesce(DetectionRun.heartbeat_at, DetectionRun.started_at) < now - STALE_RUNNING),
        and_(DetectionRun.status == "queued", DetectionRun.started_at < now - STALE_QUEUED)))
    if dataset_id is not None:
        stmt = stmt.where(DetectionRun.dataset_id == dataset_id)
    stale = db.scalars(stmt).all()
    for r in stale:
        r.status, r.error, r.finished_at = "failed", "Interrupted (server restart or worker crash); start the run again.", now
    if stale:
        db.commit()
    return len(stale)


def _due(priority: str, created: datetime) -> datetime:
    s = get_settings()
    days = {"high": s.sla_days_high, "medium": s.sla_days_medium}.get(priority, s.sla_days_low)
    return created + timedelta(days=days)


def _screen_watchlists(db: Session, run: DetectionRun, bundle) -> int:
    """Accounts whose identifier is on an active watchlist get a high-priority alert (or, if a rule
    already raised one, the hit is added to it). Exact match on trimmed, case-folded identifiers."""
    entries = db.scalars(select(WatchlistEntry).where(WatchlistEntry.active.is_(True))).all()
    if not entries or bundle.accounts.empty:
        return 0
    by_id: dict[str, list[WatchlistEntry]] = defaultdict(list)
    for e in entries:
        by_id[e.identifier.strip().casefold()].append(e)
    scope_ids = set(run.scope.get("account_ids") or []) if run.scope.get("type") == "accounts" else None
    existing = {a.primary_account_id: a for a in db.scalars(select(Alert).where(Alert.detection_run_id == run.id))}
    hits = 0
    for pk, ext in bundle.accounts["external_id"].items():
        matches = by_id.get(str(ext).strip().casefold())
        if not matches or (scope_ids is not None and int(pk) not in scope_ids):
            continue
        hits += 1
        pk = int(pk)
        entry_rules = [{"rule_key": "watchlist_match", "version": 1, "name": "Watchlist match", "category": "watchlist",
                        "context_only": False, "strength": 1.0,
                        "explanation": f"Account {ext} is on watchlist '{m.list_name}'" + (f": {m.reason}" if m.reason else "."),
                        "observed": {"list_name": m.list_name, "entry_id": m.id}} for m in matches]
        alert = existing.get(pk)
        if alert is not None:
            alert.triggered_rules = alert.triggered_rules + entry_rules
            alert.priority, alert.priority_score = "high", max(alert.priority_score, 90.0)
            alert.due_at = _due("high", alert.created_at)
            alert.title = f"Watchlist match + {alert.title}"[:255]
        else:
            now = datetime.now(UTC)
            alert = Alert(detection_run_id=run.id, dataset_id=run.dataset_id, primary_account_id=pk,
                          title=f"Watchlist match — {ext}"[:255], category="watchlist", priority="high",
                          severity_score=90.0, evidence_score=100.0, completeness_score=100.0, priority_score=90.0,
                          score_breakdown={"severity_components": [{"rule_key": "watchlist_match", "value": 90.0}],
                                           "evidence_components": [{"rule_key": "watchlist_match", "category": "watchlist",
                                                                    "context_only": False, "points": 100}],
                                           "completeness_components": {}, "weights": {},
                                           "formula": "Fixed score for a direct screening-list match",
                                           "note": "Watchlist hits are always high priority."},
                          triggered_rules=entry_rules, account_ids=[pk], transaction_count=0,
                          missing_information=["A watchlist match is on the identifier only; confirm the account "
                                               "holder's identity before acting on it."],
                          alternative_explanations=["Identifier reused or recycled", "Stale or erroneous list entry"],
                          created_at=now, due_at=_due("high", now))
            db.add(alert)
            db.flush()
        db.execute(insert(AlertEvidence), [{
            "alert_id": alert.id, "rule_key": "watchlist_match", "rule_version": 1, "indicator": "Watchlist match",
            "category": "watchlist", "transaction_id": None, "account_id": pk,
            "reason": r["explanation"], "details": r["observed"],
            "provenance": {"dataset_id": run.dataset_id, "dataset_version": run.dataset_version,
                           "detection_run_id": run.id, "watchlist_entry_id": r["observed"]["entry_id"]}}
            for r in entry_rules])
    return hits


def _execute(db, run, bundle, rules, weights, scope) -> dict:
    ctx = _context(bundle)
    tx_ts = dict(zip(ctx.tx.id.astype(int), ctx.tx.ts))
    timings, findings_by_rule, model_versions = {}, {}, []
    for r in rules:
        t0 = time.perf_counter()
        found = [f for f in RULE_TYPES[r.rule_type](ctx, r.parameters) if _in_scope(f, scope, tx_ts)]
        timings[r.rule_key] = round(time.perf_counter() - t0, 3)
        findings_by_rule[r.rule_key] = (r, found)
        if r.rule_type == "isolation_forest":
            mv = _model_version(db, bundle.dataset_id, bundle.version, r.parameters)
            mv.metrics = {"flagged_accounts": len(found), "accounts_scored": int(len(set(ctx.tx.src) | set(ctx.tx.dst)))}
            model_versions.append({"name": mv.name, "version": mv.version, "id": mv.id})
    run.model_versions = model_versions

    by_primary: dict[int, list[tuple]] = defaultdict(list)
    context_by_account: dict[int, list[tuple]] = defaultdict(list)
    for key, (rule, found) in findings_by_rule.items():
        for f in found:
            if rule.context_only:
                for acc in f.evidence_accounts or {f.primary}:
                    context_by_account[acc].append((rule, f))
            else:
                by_primary[f.primary].append((rule, f))

    needed = {t for items in by_primary.values() for _, f in items for t in f.tx_ids[:MAX_TX_EVIDENCE_PER_FINDING]}
    tx_rows = {}
    if needed:
        for row in db.execute(select(Transaction.id, Transaction.transaction_id, Transaction.source_record_id,
                                     Transaction.import_job_id).where(Transaction.id.in_(needed))):
            tx_rows[row.id] = row
    first_seen = pd.concat([ctx.tx.groupby("src").ts.min(), ctx.tx.groupby("dst").ts.min()]).groupby(level=0).min()
    has_devices = not bundle.device_links.empty
    channel_known = dict(zip(ctx.tx.id.astype(int), ctx.tx.channel.notna()))

    alerts_created = 0
    for primary, items in sorted(by_primary.items()):
        context = [(r, f) for (r, f) in context_by_account.get(primary, [])
                   if f.primary == primary or primary in f.evidence_accounts]
        # dedupe context findings (shared_device yields one finding per device member)
        seen, ctx_items = set(), []
        for r, f in context:
            k = (r.rule_key, json.dumps(f.observed, sort_keys=True, default=str))
            if k not in seen:
                seen.add(k)
                ctx_items.append((r, f))
        all_items = items + ctx_items
        tx_ids = sorted({t for _, f in items for t in f.tx_ids})
        times = [tx_ts[t] for t in tx_ids if t in tx_ts]
        first_act = min(times) if times else None

        missing = [KYC_GAP]
        acc = bundle.accounts.loc[primary]
        if not acc.account_type:
            missing.append("Account type is unknown, so type-based exclusions (merchant, business) could not apply.")
        if acc.account_created_at is None or pd.isna(acc.account_created_at):
            missing.append("Account opening date is not available.")
        history_days = (first_act - first_seen.get(primary, first_act)).days if first_act is not None else 0
        if history_days < 30:
            missing.append(f"Only {history_days} days of prior activity: baseline-based rules have little or no history to compare against.")
        unknown_channel = sum(1 for t in tx_ids if not channel_known.get(t, True))
        if unknown_channel:
            missing.append(f"Channel is missing for {unknown_channel} supporting transactions.")
        if not has_devices:
            missing.append("No device data in this dataset; device relationships could not be checked.")
        completeness_parts = {
            "account_metadata": 1.0 if acc.account_type and not pd.isna(acc.account_created_at) else 0.5 if acc.account_type else 0.0,
            "history": min(1.0, history_days / 60),
            "channel_coverage": 1 - unknown_channel / len(tx_ids) if tx_ids else 1.0,
            "device_data": 1.0 if has_devices else 0.0,
        }
        scores = score_alert(all_items, completeness_parts, weights)
        top = sorted(items, key=lambda x: -x[1].strength)
        subjects = sorted({a for _, f in items for a in f.subjects} | {primary})
        names = list(dict.fromkeys(r.name for r, _ in top))
        alert = Alert(
            detection_run_id=run.id, dataset_id=bundle.dataset_id, primary_account_id=primary,
            title=f"{' + '.join(names[:2])}{' (+%d more)' % (len(names) - 2) if len(names) > 2 else ''} — {bundle.ext(primary)}",
            category=top[0][0].category, priority=scores["priority"], severity_score=scores["severity"],
            evidence_score=scores["evidence"], completeness_score=scores["completeness"],
            priority_score=scores["priority_score"], score_breakdown=scores["breakdown"],
            triggered_rules=[{"rule_key": r.rule_key, "version": r.version, "name": r.name, "category": r.category,
                              "context_only": r.context_only, "explanation": _render(r.explanation_template, f.observed, r.parameters),
                              "strength": round(f.strength, 3), "observed": f.observed} for r, f in all_items],
            account_ids=subjects, transaction_count=len(tx_ids),
            first_activity=first_act.to_pydatetime() if first_act is not None else None,
            last_activity=max(times).to_pydatetime() if times else None,
            missing_information=missing,
            alternative_explanations=list(dict.fromkeys(e for r, _ in all_items for e in r.alternative_explanations)),
            due_at=_due(scores["priority"], datetime.now(UTC)),
        )
        db.add(alert)
        db.flush()
        evidence = []
        for r, f in all_items:
            reason = _render(r.explanation_template, f.observed, r.parameters)
            prov = {"dataset_id": bundle.dataset_id, "dataset_version": bundle.version, "detection_run_id": run.id}
            for a in sorted(f.evidence_accounts or {f.primary}):
                evidence.append({"alert_id": alert.id, "rule_key": r.rule_key, "rule_version": r.version,
                                 "indicator": r.name, "category": r.category, "transaction_id": None, "account_id": a,
                                 "reason": reason, "details": {"observed": f.observed, "parameters": r.parameters,
                                                               "context_only": r.context_only}, "provenance": prov})
            for t in f.tx_ids[:MAX_TX_EVIDENCE_PER_FINDING]:
                row = tx_rows.get(t)
                if row is None:
                    continue
                evidence.append({"alert_id": alert.id, "rule_key": r.rule_key, "rule_version": r.version,
                                 "indicator": r.name, "category": r.category, "transaction_id": t, "account_id": None,
                                 "reason": f"Transaction {row.transaction_id} is part of the pattern: {reason}",
                                 "details": {"transaction_ref": row.transaction_id},
                                 "provenance": {**prov, "source_record_id": row.source_record_id,
                                                "import_job_id": row.import_job_id}})
        if evidence:
            db.execute(insert(AlertEvidence), evidence)
        alerts_created += 1

    return {"alerts": alerts_created, "rule_seconds": timings,
            "findings": {k: len(v[1]) for k, v in findings_by_rule.items()},
            "transactions_evaluated": int(len(ctx.tx)), "accounts": int(len(bundle.accounts))}


def compare_runs(db: Session, a: DetectionRun, b: DetectionRun) -> dict:
    def index(run):
        return {al.primary_account_id: al for al in db.scalars(select(Alert).where(Alert.detection_run_id == run.id))}
    ia, ib = index(a), index(b)
    va = {r["rule_key"]: r for r in a.rule_versions}
    vb = {r["rule_key"]: r for r in b.rule_versions}
    rule_changes = [{"rule_key": k, "run_a": va.get(k, {}).get("version"), "run_b": vb.get(k, {}).get("version"),
                     "parameters_a": va.get(k, {}).get("parameters"), "parameters_b": vb.get(k, {}).get("parameters")}
                    for k in sorted(set(va) | set(vb)) if va.get(k) != vb.get(k)]
    brief = lambda al: {"alert_id": al.id, "title": al.title, "priority_score": round(al.priority_score, 1)}  # noqa: E731
    return {
        "run_a": a.id, "run_b": b.id, "dataset_versions": [a.dataset_version, b.dataset_version],
        "scoring_versions": [a.scoring_version, b.scoring_version], "rule_changes": rule_changes,
        "only_in_a": [brief(ia[k]) for k in sorted(set(ia) - set(ib))],
        "only_in_b": [brief(ib[k]) for k in sorted(set(ib) - set(ia))],
        "in_both": [{"account_id": k, "a": brief(ia[k]), "b": brief(ib[k]),
                     "priority_change": round(ib[k].priority_score - ia[k].priority_score, 1)}
                    for k in sorted(set(ia) & set(ib))],
    }
