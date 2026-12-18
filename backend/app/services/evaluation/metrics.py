"""Compare detection output with synthetic ground truth. This is the ONLY module that reads
simulation_ground_truth, and it does so after detection has finished."""
import time
import zlib
from datetime import UTC, datetime

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import average_precision_score, precision_recall_curve
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, Alert, DetectionRun, ModelVersion, SimulationExperiment, SimulationGroundTruth
from app.services.detection.rules import FEATURES, account_features, isolation_forest
from app.services.detection.runner import _context
from app.services.graph_engine import engine

KS = [10, 25, 50, 100]
DISCLAIMER = ("Measured on synthetic data whose patterns were designed by the same team as the rules. "
              "These numbers do not demonstrate effectiveness on real banking data.")


def ranking_metrics(scores: pd.Series, positives: set[int]) -> dict:
    """scores: account -> score (0 = not flagged). Accounts are the evaluation unit."""
    y = scores.index.isin(list(positives)).astype(int)
    s = scores.values
    flagged = s > 0
    tp = int((flagged & (y == 1)).sum())
    fp = int((flagged & (y == 0)).sum())
    fn = int((~flagged & (y == 1)).sum())
    tn = int((~flagged & (y == 0)).sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    order = np.lexsort((scores.index.values, -s))  # score desc, account id asc for ties
    ranked = y[order]
    at_k = {}
    for k in KS:
        k_eff = min(k, len(ranked))
        hits = int(ranked[:k_eff].sum())
        at_k[str(k)] = {"precision": round(hits / k_eff, 4) if k_eff else 0.0,
                        "recall": round(hits / y.sum(), 4) if y.sum() else 0.0}
    curve = []
    if y.sum() and len(set(s)) > 1:
        p, r, _ = precision_recall_curve(y, s)
        idx = np.unique(np.linspace(0, len(p) - 1, min(len(p), 60)).astype(int))
        curve = [{"precision": round(float(p[i]), 4), "recall": round(float(r[i]), 4)} for i in idx]
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(f1, 4), "pr_auc": round(float(average_precision_score(y, s)), 4) if y.sum() and len(set(s)) > 1 else None,
            "at_k": at_k, "pr_curve": curve, "flagged": int(flagged.sum()), "positives": int(y.sum()), "accounts": int(len(y))}


def _labels(db: Session, exp: SimulationExperiment, ext_to_pk: dict[str, int]):
    truth = db.scalars(select(SimulationGroundTruth).where(SimulationGroundTruth.experiment_id == exp.id)).all()
    positives = {ext_to_pk[t.account_external_id] for t in truth if t.is_suspicious_pattern and t.account_external_id in ext_to_pk}
    patterns: dict[str, dict] = {}
    for t in truth:
        if t.is_suspicious_pattern:
            p = patterns.setdefault(t.pattern_id, {"pattern_type": t.pattern_type, "accounts": set()})
            p["accounts"].add(ext_to_pk.get(t.account_external_id))
    return positives, patterns


def _coverage(flagged: set[int], patterns: dict, names: dict) -> dict:
    detected, missed = [], []
    for pid, p in sorted(patterns.items()):
        hit = p["accounts"] & flagged
        (detected if hit else missed).append({"pattern_id": pid, "pattern_type": p["pattern_type"],
                                              "accounts": len(p["accounts"]), "accounts_flagged": len(hit)})
    by_type: dict[str, list] = {}
    for d in detected + missed:
        by_type.setdefault(d["pattern_type"], []).append(d["accounts_flagged"] > 0)
    return {"patterns_total": len(patterns), "patterns_detected": len(detected),
            "coverage": round(len(detected) / len(patterns), 4) if patterns else None,
            "by_type": {k: {"total": len(v), "detected": sum(v)} for k, v in by_type.items()},
            "missed_patterns": missed}


def supervised_experiment(features: pd.DataFrame, positives: set[int], patterns: dict, starts: dict, seed: int) -> dict:
    """Gradient boosting on account features with a temporal, group-aware split:
    patterns (connected groups) never straddle train and test, and earlier patterns train
    while later patterns test. Normal accounts are split by a stable hash."""
    group_of = {a: pid for pid, p in patterns.items() for a in p["accounts"]}
    ordered = sorted(patterns, key=lambda pid: starts.get(pid, pd.Timestamp.max.tz_localize("UTC")))
    cut = max(1, int(len(ordered) * 0.6))
    train_groups = set(ordered[:cut])
    in_train = np.array([group_of[a] in train_groups if a in group_of else zlib.crc32(str(a).encode()) % 10 < 6
                         for a in features.index])
    y = features.index.isin(list(positives)).astype(int)
    if len(ordered) < 3 or y[in_train].sum() < 2 or y[~in_train].sum() < 1:
        return {"status": "skipped", "reason": "Not enough labelled patterns for a temporal train/test split (need at least 3)."}
    model = GradientBoostingClassifier(random_state=seed, n_estimators=150, max_depth=3)
    model.fit(features.values[in_train], y[in_train])
    proba = model.predict_proba(features.values[~in_train])[:, 1]
    test_idx = features.index[~in_train]
    test_pos = positives & set(test_idx)
    # Threshold 0.5 decides "flagged"; ranking metrics use the raw probabilities.
    m = ranking_metrics(pd.Series(np.where(proba >= 0.5, proba, 0.0), index=test_idx), test_pos)
    raw = ranking_metrics(pd.Series(proba, index=test_idx), test_pos)
    m.update(pr_auc=raw["pr_auc"], pr_curve=raw["pr_curve"], at_k=raw["at_k"])
    importance = sorted(zip(FEATURES, model.feature_importances_), key=lambda kv: -kv[1])
    return {"status": "completed", "train_accounts": int(in_train.sum()), "test_accounts": int((~in_train).sum()),
            "train_patterns": cut, "test_patterns": len(ordered) - cut, "metrics": m,
            "feature_importance": [{"feature": k, "importance": round(float(v), 4)} for k, v in importance],
            "split": "temporal + group-aware (patterns ordered by start time; 60% earliest train, rest test)"}


def evaluate(db: Session, exp: SimulationExperiment, run: DetectionRun) -> dict:
    t0 = time.perf_counter()
    if exp.dataset_id != run.dataset_id:
        raise ValueError("The detection run belongs to a different dataset")
    accounts = dict(db.execute(select(Account.external_id, Account.id).where(Account.dataset_id == exp.dataset_id)).all())
    names = {v: k for k, v in accounts.items()}
    positives, patterns = _labels(db, exp, accounts)
    universe = pd.Index(sorted(accounts.values()))

    # 1. Rule-based / combined: score = highest alert priority containing the account.
    alert_score = pd.Series(0.0, index=universe)
    core_score = pd.Series(0.0, index=universe)
    for a in db.scalars(select(Alert).where(Alert.detection_run_id == run.id)):
        for acc in a.account_ids:
            alert_score[acc] = max(alert_score[acc], a.priority_score)
            core = sum(1 for r in a.triggered_rules if not r["context_only"])
            core_score[acc] = max(core_score[acc], a.severity_score + core)
    combined = ranking_metrics(alert_score, positives)
    combined["coverage"] = _coverage(set(alert_score.index[alert_score > 0]), patterns, names)
    rules_only = ranking_metrics(core_score, positives)

    # 2. Statistical anomaly alone (Isolation Forest scores, no rules).
    bundle = engine.load(db, exp.dataset_id)
    ctx = _context(bundle)
    if_params = next((r["parameters"] for r in run.rule_versions if r["rule_key"] == "statistical_outlier"),
                     {"contamination": 0.02, "n_estimators": 200, "random_state": 0})
    anomaly = pd.Series(0.0, index=universe)
    for f in isolation_forest(ctx, if_params):
        anomaly[f.primary] = f.observed["anomaly_score"]
    anomaly_m = ranking_metrics(anomaly, positives)
    anomaly_m["coverage"] = _coverage(set(anomaly.index[anomaly > 0]), patterns, names)

    # 3. Supervised experiment (labels used only here, with a leakage-aware split).
    feats = account_features(ctx).reindex(universe).fillna(0)
    tx = ctx.tx
    starts = {}
    for pid, p in patterns.items():
        involved = tx[tx.src.isin(p["accounts"]) | tx.dst.isin(p["accounts"])]
        if not involved.empty:
            starts[pid] = involved.ts.min()
    supervised = supervised_experiment(feats, positives, patterns, starts, exp.seed)
    if supervised["status"] == "completed":
        mv = ModelVersion(name="gradient_boosting_experiment", version=f"exp{exp.id}-run{run.id}",
                          model_type="supervised", training_dataset_id=exp.dataset_id,
                          feature_definitions={"features": FEATURES}, config={"n_estimators": 150, "max_depth": 3, "seed": exp.seed,
                                                                              "split": supervised["split"]},
                          metrics=supervised["metrics"] | {"feature_importance": supervised["feature_importance"]},
                          limitations="Trained on synthetic labels only; research use in the Scenario Lab, never used for alerting.")
        db.add(mv)
        db.flush()
        supervised["model_version_id"] = mv.id

    result = {
        "evaluated_at": datetime.now(UTC).isoformat(), "experiment_id": exp.id, "detection_run_id": run.id,
        "rule_versions": [{"rule_key": r["rule_key"], "version": r["version"]} for r in run.rule_versions],
        "unit": "account", "methods": {"combined_alerts": combined, "rules_core_only": rules_only,
                                       "isolation_forest_only": anomaly_m, "supervised_experiment": supervised},
        "detection_runtime_seconds": round(sum(run.stats.get("rule_seconds", {}).values()), 3),
        "evaluation_runtime_seconds": round(time.perf_counter() - t0, 3),
        "warnings": [w for w in [
            "Low precision: most flagged accounts are not part of injected patterns." if combined["precision"] < 0.5 and combined["flagged"] else None,
            "Low recall: most injected pattern accounts were not flagged." if combined["recall"] < 0.5 and combined["positives"] else None,
            "No suspicious patterns in this experiment, so precision/recall are undefined; check false positives only." if not combined["positives"] else None,
        ] if w],
        "disclaimer": DISCLAIMER,
    }
    exp.evaluations = [*exp.evaluations, result]
    db.commit()
    return result
