"""Versioned rule and scoring configuration stored in the database."""
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import DetectionRule, ScoringConfig, User
from app.services import audit
from app.services.detection.catalog import DEFAULT_RULES, DEFAULT_SCORING
from app.services.detection.rules import RULE_TYPES


def ensure_defaults(db: Session) -> None:
    existing = set(db.scalars(select(DetectionRule.rule_key).distinct()))
    added = False
    for r in DEFAULT_RULES:
        if r["rule_key"] not in existing:
            db.add(DetectionRule(version=1, is_current=True, enabled=True, change_note="Initial version",
                                 **{"context_only": False, **r}))
            added = True
    if db.scalar(select(func.count(ScoringConfig.id))) == 0:
        db.add(ScoringConfig(version=1, weights=DEFAULT_SCORING, is_current=True))
        added = True
    if added:
        db.commit()


def current_rules(db: Session) -> list[DetectionRule]:
    ensure_defaults(db)
    return list(db.scalars(select(DetectionRule).where(DetectionRule.is_current).order_by(DetectionRule.rule_key)))


def current_scoring(db: Session) -> ScoringConfig:
    ensure_defaults(db)
    return db.scalar(select(ScoringConfig).where(ScoringConfig.is_current))


def update_rule(db: Session, rule_key: str, user: User, parameters: dict | None, enabled: bool | None,
                severity: dict | None, change_note: str) -> DetectionRule:
    ensure_defaults(db)
    cur = db.scalar(select(DetectionRule).where(DetectionRule.rule_key == rule_key, DetectionRule.is_current))
    if cur is None:
        raise LookupError(f"Rule '{rule_key}' not found")
    new_params = {**cur.parameters, **(parameters or {})}
    unknown = set(new_params) - set(cur.parameters)
    if unknown:
        raise ValueError(f"Unknown parameters for {rule_key}: {', '.join(sorted(unknown))}")
    for k, v in new_params.items():
        if type(v) is not type(cur.parameters[k]) and not (isinstance(v, (int, float)) and isinstance(cur.parameters[k], (int, float))):
            raise ValueError(f"Parameter '{k}' must be of type {type(cur.parameters[k]).__name__}")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0:
            raise ValueError(f"Parameter '{k}' must not be negative")
    if cur.rule_type not in RULE_TYPES:
        raise ValueError(f"Unknown rule type {cur.rule_type}")
    db.execute(update(DetectionRule).where(DetectionRule.rule_key == rule_key).values(is_current=False))
    new = DetectionRule(
        rule_key=cur.rule_key, version=cur.version + 1, name=cur.name, description=cur.description,
        category=cur.category, rule_type=cur.rule_type, parameters=new_params,
        severity={**cur.severity, **(severity or {})}, required_fields=cur.required_fields,
        explanation_template=cur.explanation_template, alternative_explanations=cur.alternative_explanations,
        context_only=cur.context_only, enabled=cur.enabled if enabled is None else enabled, is_current=True,
        change_note=change_note, created_by=user.id)
    db.add(new)
    db.flush()
    audit.record(db, user, "rule.updated", "detection_rule", f"{rule_key}@{new.version}",
                 previous_version=cur.version, parameters=new_params, enabled=new.enabled, note=change_note)
    db.commit()
    return new


def update_scoring(db: Session, user: User, weights: dict) -> ScoringConfig:
    cur = current_scoring(db)
    merged = {**cur.weights, **weights}
    if abs(merged["severity"] + merged["evidence"] + merged["completeness"] - 1) > 1e-6:
        raise ValueError("severity + evidence + completeness weights must sum to 1")
    db.execute(update(ScoringConfig).values(is_current=False))
    new = ScoringConfig(version=cur.version + 1, weights=merged, is_current=True, created_by=user.id)
    db.add(new)
    audit.record(db, user, "scoring.updated", "scoring_config", new.version, weights=merged)
    db.commit()
    return new


def rule_out(r: DetectionRule) -> dict:
    return {"id": r.id, "rule_key": r.rule_key, "version": r.version, "name": r.name, "description": r.description,
            "category": r.category, "rule_type": r.rule_type, "parameters": r.parameters, "severity": r.severity,
            "required_fields": r.required_fields, "explanation_template": r.explanation_template,
            "alternative_explanations": r.alternative_explanations, "context_only": r.context_only,
            "enabled": r.enabled, "is_current": r.is_current, "change_note": r.change_note,
            "created_at": r.created_at.isoformat() if r.created_at else None}
