"""Alert review workflow, investigations, notes, conclusions. Every change writes an audit event;
alert evidence is never modified here."""
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Account, Alert, AlertEvidence, AnalystFeedback, AuditEvent, Investigation, InvestigationAlert,
    InvestigationNote, Transaction, User,
)
from app.repositories.common import iso
from app.services import audit

ALERT_STATUSES = ["new", "under_review", "investigation_in_progress", "escalated",
                  "closed_insufficient_evidence", "closed_false_positive", "closed_no_further_action"]
FEEDBACK = ["potentially_relevant", "not_enough_information", "false_positive",
            "requires_further_investigation", "closed_after_review"]
INVESTIGATION_STATUSES = ["open", "in_progress", "pending_review", "closed"]
CONCLUSIONS = ["inconclusive", "no_concern_identified", "warrants_escalation", "insufficient_information", "other"]


def now() -> datetime:
    return datetime.now(UTC)


def ext_ids(db: Session, ids) -> dict[int, str]:
    ids = list(set(ids))
    if not ids:
        return {}
    return dict(db.execute(select(Account.id, Account.external_id).where(Account.id.in_(ids))).all())


def alert_summary(a: Alert, names: dict[int, str]) -> dict:
    return {"id": a.id, "title": a.title, "dataset_id": a.dataset_id, "detection_run_id": a.detection_run_id,
            "primary_account_id": a.primary_account_id, "primary_account": names.get(a.primary_account_id),
            "category": a.category, "priority": a.priority, "priority_score": a.priority_score,
            "severity_score": a.severity_score, "evidence_score": a.evidence_score,
            "completeness_score": a.completeness_score, "status": a.status, "assigned_to": a.assigned_to,
            "account_count": len(a.account_ids), "transaction_count": a.transaction_count,
            "rules": [r["rule_key"] for r in a.triggered_rules],
            "first_activity": iso(a.first_activity), "last_activity": iso(a.last_activity),
            "created_at": iso(a.created_at), "updated_at": iso(a.updated_at), "due_at": iso(a.due_at),
            "overdue": is_overdue(a), "pending_status": a.pending_status,
            "closure_requested_by": a.closure_requested_by}


def is_overdue(a: Alert) -> bool:
    if a.due_at is None or a.status.startswith("closed"):
        return False
    due = a.due_at if a.due_at.tzinfo else a.due_at.replace(tzinfo=UTC)  # SQLite drops tzinfo
    return due < now()


def alert_detail(db: Session, a: Alert) -> dict:
    evidence = db.scalars(select(AlertEvidence).where(AlertEvidence.alert_id == a.id).order_by(AlertEvidence.id)).all()
    tx_ids = [e.transaction_id for e in evidence if e.transaction_id]
    txs = db.scalars(select(Transaction).where(Transaction.id.in_(tx_ids)).order_by(Transaction.timestamp)).all() if tx_ids else []
    acc_ids = set(a.account_ids) | {a.primary_account_id} | {t.from_account_id for t in txs} | {t.to_account_id for t in txs} \
        | {e.account_id for e in evidence if e.account_id}
    names = ext_ids(db, acc_ids)
    feedback = db.scalars(select(AnalystFeedback).where(AnalystFeedback.alert_id == a.id).order_by(AnalystFeedback.id)).all()
    users = dict(db.execute(select(User.id, User.username)).all())
    inv = db.scalars(select(InvestigationAlert.investigation_id).where(InvestigationAlert.alert_id == a.id)).all()
    related = []
    for other in db.scalars(select(Alert).where(Alert.dataset_id == a.dataset_id, Alert.id != a.id,
                                                Alert.detection_run_id == a.detection_run_id)):
        shared = set(other.account_ids) & set(a.account_ids)
        if shared:
            related.append({"alert_id": other.id, "title": other.title, "shared_accounts": sorted(names.get(x, str(x)) for x in shared)})
    return {
        **alert_summary(a, names),
        "flagged_accounts": [{"account_id": i, "account": names.get(i)} for i in a.account_ids],
        "connected_accounts": sorted(names[i] for i in acc_ids if i in names),
        "triggered_rules": a.triggered_rules, "score_breakdown": a.score_breakdown,
        "missing_information": a.missing_information, "alternative_explanations": a.alternative_explanations,
        "evidence": [{"id": e.id, "rule_key": e.rule_key, "rule_version": e.rule_version, "indicator": e.indicator,
                      "category": e.category, "transaction_id": e.transaction_id, "account_id": e.account_id,
                      "account": names.get(e.account_id), "reason": e.reason, "details": e.details,
                      "provenance": e.provenance, "created_at": iso(e.created_at)} for e in evidence],
        "transactions": [{"id": t.id, "transaction_id": t.transaction_id, "from_account": names.get(t.from_account_id),
                          "to_account": names.get(t.to_account_id), "timestamp": iso(t.timestamp), "amount": str(t.amount),
                          "currency": t.currency, "channel": t.channel, "status": t.status,
                          "source_record_id": t.source_record_id} for t in txs],
        "feedback": [{"id": f.id, "feedback": f.feedback, "explanation": f.explanation, "user": users.get(f.user_id),
                      "created_at": iso(f.created_at)} for f in feedback],
        "investigation_ids": list(inv), "related_alerts": related,
        "disclaimer": "This alert is an analytical lead generated by automated rules. It is not a finding of wrongdoing "
                      "and requires contextual human review.",
    }


def set_alert_status(db: Session, a: Alert, user: User, status: str | None, assigned_to: int | None, note: str = "",
                     commit: bool = True) -> Alert:
    changes = {}
    if status and status != a.status and status.startswith("closed") and needs_four_eyes(a):
        if status not in ALERT_STATUSES:
            raise ValueError(f"Unknown status '{status}'")
        # Four-eyes: record the request instead of closing; a different reviewer must approve it.
        if a.pending_status and a.closure_requested_by != user.id:
            raise ValueError("A closure is already awaiting approval; approve or reject it instead")
        changes["closure_requested"] = [a.pending_status, status]
        a.pending_status, a.closure_requested_by, a.closure_requested_at = status, user.id, now()
        status = None
    if status and status != a.status:
        if status not in ALERT_STATUSES:
            raise ValueError(f"Unknown status '{status}'")
        changes["status"] = [a.status, status]
        a.pending_status = a.closure_requested_by = a.closure_requested_at = None
        a.status = status
        if a.first_reviewed_at is None and status != "new":
            a.first_reviewed_at = now()
        a.closed_at = now() if status.startswith("closed") else None
    assignee = None
    if assigned_to is not None and assigned_to != a.assigned_to:
        assignee = db.get(User, assigned_to) if assigned_to else None
        if assigned_to and (assignee is None or not assignee.is_active):
            raise ValueError("Assignee not found or inactive")
        changes["assigned_to"] = [a.assigned_to, assigned_to or None]
        a.assigned_to = assigned_to or None
    if changes:
        a.updated_at = now()
        audit.record(db, user, "alert.updated", "alert", a.id, changes=changes, note=note)
        if commit:
            db.commit()
        if assignee is not None and assignee.id != user.id:
            from app.services import notify
            notify.assigned(a.id, assignee.username, user.username)
    return a


def needs_four_eyes(a: Alert) -> bool:
    from app.core.config import get_settings
    wanted = {p.strip() for p in get_settings().four_eyes_priorities.split(",") if p.strip()}
    return a.priority in wanted


def decide_closure(db: Session, a: Alert, user: User, approve: bool, note: str = "") -> Alert:
    """Second person approves (alert closes with the requested status) or rejects (request cleared)."""
    if not a.pending_status:
        raise ValueError("No closure is awaiting approval for this alert")
    if a.closure_requested_by == user.id:
        raise PermissionError("The person who requested the closure cannot approve or reject it")
    requested, requester = a.pending_status, a.closure_requested_by
    a.pending_status = a.closure_requested_by = a.closure_requested_at = None
    if approve:
        before = a.status
        a.status, a.closed_at, a.updated_at = requested, now(), now()
        if a.first_reviewed_at is None:
            a.first_reviewed_at = now()
        audit.record(db, user, "alert.closure_approved", "alert", a.id, changes={"status": [before, requested]},
                     requested_by=requester, note=note)
    else:
        a.updated_at = now()
        audit.record(db, user, "alert.closure_rejected", "alert", a.id, requested_status=requested,
                     requested_by=requester, note=note)
    db.commit()
    return a


def add_feedback(db: Session, a: Alert, user: User, feedback: str, explanation: str) -> AnalystFeedback:
    if feedback not in FEEDBACK:
        raise ValueError(f"Unknown feedback '{feedback}'")
    if feedback == "false_positive" and len(explanation.strip()) < 5:
        raise ValueError("Please explain why this alert is a false positive")
    f = AnalystFeedback(alert_id=a.id, user_id=user.id, feedback=feedback, explanation=explanation)
    db.add(f)
    if a.first_reviewed_at is None:
        a.first_reviewed_at = now()
    db.flush()
    audit.record(db, user, "alert.feedback", "alert", a.id, feedback=feedback, feedback_id=f.id, explanation=explanation)
    db.commit()
    return f


def suggest_groups(db: Session, dataset_id: int, run_id: int | None = None, min_overlap: float = 0.2) -> list[dict]:
    """Group open alerts whose flagged accounts overlap (Jaccard >= min_overlap)."""
    stmt = select(Alert).where(Alert.dataset_id == dataset_id, ~Alert.status.like("closed%"))
    if run_id:
        stmt = stmt.where(Alert.detection_run_id == run_id)
    alerts = db.scalars(stmt).all()
    parent = {a.id: a.id for a in alerts}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(alerts):
        sa = set(a.account_ids)
        for b in alerts[i + 1:]:
            sb = set(b.account_ids)
            if sa & sb and len(sa & sb) / len(sa | sb) >= min_overlap:
                parent[find(a.id)] = find(b.id)
    groups: dict[int, list[Alert]] = {}
    for a in alerts:
        groups.setdefault(find(a.id), []).append(a)
    names = ext_ids(db, {x for a in alerts for x in a.account_ids})
    return [{"alert_ids": [a.id for a in g], "titles": [a.title for a in g],
             "accounts": sorted({names.get(x, str(x)) for a in g for x in a.account_ids}),
             "max_priority_score": max(a.priority_score for a in g)}
            for g in sorted(groups.values(), key=lambda g: -max(a.priority_score for a in g)) if len(g) > 1]


# ------------------------------------------------------------------ investigations ------
def create_investigation(db: Session, user: User, title: str, description: str, alert_ids: list[int],
                         priority: str, assigned_to: int | None) -> Investigation:
    alerts = db.scalars(select(Alert).where(Alert.id.in_(alert_ids))).all() if alert_ids else []
    if len(alerts) != len(set(alert_ids)):
        raise ValueError("One or more alerts were not found")
    datasets = {a.dataset_id for a in alerts}
    if len(datasets) > 1:
        raise ValueError("All alerts in an investigation must come from the same dataset")
    inv = Investigation(title=title, description=description, dataset_id=datasets.pop() if datasets else None,
                        priority=priority, assigned_to=assigned_to or user.id, created_by=user.id, status="open")
    db.add(inv)
    db.flush()
    for a in alerts:
        db.add(InvestigationAlert(investigation_id=inv.id, alert_id=a.id))
        if not a.status.startswith("closed"):
            set_alert_status(db, a, user, "investigation_in_progress", None, f"Added to investigation {inv.id}")
    audit.record(db, user, "investigation.created", "investigation", inv.id, title=title, alert_ids=alert_ids)
    db.commit()
    return inv


def add_alerts(db: Session, inv: Investigation, user: User, alert_ids: list[int]) -> None:
    existing = set(db.scalars(select(InvestigationAlert.alert_id).where(InvestigationAlert.investigation_id == inv.id)))
    for a in db.scalars(select(Alert).where(Alert.id.in_(alert_ids))):
        if inv.dataset_id and a.dataset_id != inv.dataset_id:
            raise ValueError(f"Alert {a.id} belongs to a different dataset")
        if a.id not in existing:
            db.add(InvestigationAlert(investigation_id=inv.id, alert_id=a.id))
            inv.dataset_id = inv.dataset_id or a.dataset_id
    inv.updated_at = now()
    audit.record(db, user, "investigation.alerts_added", "investigation", inv.id, alert_ids=alert_ids)
    db.commit()


def involved(db: Session, inv: Investigation) -> tuple[list[Alert], set[int], list[int]]:
    alerts = db.scalars(select(Alert).join(InvestigationAlert, InvestigationAlert.alert_id == Alert.id)
                        .where(InvestigationAlert.investigation_id == inv.id).order_by(Alert.id)).all()
    accounts = {x for a in alerts for x in a.account_ids} | {a.primary_account_id for a in alerts}
    tx_ids = sorted(set(db.scalars(select(AlertEvidence.transaction_id).where(
        AlertEvidence.alert_id.in_([a.id for a in alerts]), AlertEvidence.transaction_id.is_not(None))))) if alerts else []
    return alerts, accounts, tx_ids


def investigation_detail(db: Session, inv: Investigation) -> dict:
    alerts, accounts, tx_ids = involved(db, inv)
    txs = db.scalars(select(Transaction).where(Transaction.id.in_(tx_ids)).order_by(Transaction.timestamp)).all() if tx_ids else []
    accounts_all = accounts | {t.from_account_id for t in txs} | {t.to_account_id for t in txs}
    names = ext_ids(db, accounts_all)
    users = dict(db.execute(select(User.id, User.username)).all())
    notes = db.scalars(select(InvestigationNote).where(InvestigationNote.investigation_id == inv.id).order_by(InvestigationNote.id)).all()
    evidence = db.scalars(select(AlertEvidence).where(AlertEvidence.alert_id.in_([a.id for a in alerts])).order_by(AlertEvidence.id)).all() if alerts else []
    alert_ids = [a.id for a in alerts]
    log = db.scalars(select(AuditEvent).where(
        ((AuditEvent.entity_type == "investigation") & (AuditEvent.entity_id == str(inv.id)))
        | ((AuditEvent.entity_type == "alert") & AuditEvent.entity_id.in_([str(i) for i in alert_ids]))
    ).order_by(AuditEvent.id)).all()
    return {
        "id": inv.id, "title": inv.title, "description": inv.description, "dataset_id": inv.dataset_id,
        "dataset_deleted": inv.dataset_deleted, "status": inv.status, "priority": inv.priority,
        "assigned_to": inv.assigned_to, "assigned_to_name": users.get(inv.assigned_to),
        "created_by": users.get(inv.created_by), "created_at": iso(inv.created_at), "updated_at": iso(inv.updated_at),
        "conclusion": inv.conclusion, "conclusion_reasoning": inv.conclusion_reasoning,
        "disagrees_with_algorithm": inv.disagrees_with_algorithm, "concluded_by": users.get(inv.concluded_by),
        "concluded_at": iso(inv.concluded_at),
        "flagged_account_count": len(accounts), "connected_account_count": len(accounts_all),
        "transaction_count": len(txs),
        "date_range": [iso(txs[0].timestamp), iso(txs[-1].timestamp)] if txs else [None, None],
        "alerts": [alert_summary(a, names) for a in alerts],
        "accounts": sorted([{"account_id": i, "account": names.get(i), "flagged": i in accounts} for i in accounts_all],
                           key=lambda x: (not x["flagged"], x["account"] or "")),
        "transactions": [{"id": t.id, "transaction_id": t.transaction_id, "from_account": names.get(t.from_account_id),
                          "to_account": names.get(t.to_account_id), "timestamp": iso(t.timestamp), "amount": str(t.amount),
                          "currency": t.currency, "channel": t.channel, "status": t.status,
                          "source_record_id": t.source_record_id} for t in txs],
        "evidence": [{"id": e.id, "alert_id": e.alert_id, "rule_key": e.rule_key, "rule_version": e.rule_version,
                      "indicator": e.indicator, "transaction_id": e.transaction_id, "account": names.get(e.account_id),
                      "reason": e.reason, "provenance": e.provenance, "created_at": iso(e.created_at)} for e in evidence],
        "notes": [{"id": n.id, "author": users.get(n.author_id), "author_id": n.author_id, "note_type": n.note_type,
                   "body": n.body, "transaction_refs": n.transaction_refs, "created_at": iso(n.created_at),
                   "edited_at": iso(n.edited_at)} for n in notes],
        "audit_log": [{"id": e.id, "user": users.get(e.user_id), "action": e.action, "entity_type": e.entity_type,
                       "entity_id": e.entity_id, "details": e.details, "created_at": iso(e.created_at)} for e in log],
    }


def update_investigation(db: Session, inv: Investigation, user: User, fields: dict) -> Investigation:
    changes = {}
    for key in ("title", "description", "priority", "assigned_to", "status"):
        if key in fields and fields[key] is not None and fields[key] != getattr(inv, key):
            if key == "status" and fields[key] not in INVESTIGATION_STATUSES:
                raise ValueError(f"Unknown status '{fields[key]}'")
            changes[key] = [getattr(inv, key), fields[key]]
            setattr(inv, key, fields[key])
    if fields.get("conclusion"):
        if fields["conclusion"] not in CONCLUSIONS:
            raise ValueError(f"Unknown conclusion '{fields['conclusion']}'")
        reasoning = (fields.get("conclusion_reasoning") or "").strip()
        if len(reasoning) < 10:
            raise ValueError("A conclusion needs supporting reasoning (at least 10 characters)")
        changes["conclusion"] = [inv.conclusion, fields["conclusion"]]
        inv.conclusion, inv.conclusion_reasoning = fields["conclusion"], reasoning
        inv.disagrees_with_algorithm = bool(fields.get("disagrees_with_algorithm"))
        inv.concluded_by, inv.concluded_at = user.id, now()
    if changes:
        inv.updated_at = now()
        audit.record(db, user, "investigation.updated", "investigation", inv.id, changes=changes,
                     reasoning=fields.get("conclusion_reasoning"),
                     disagrees_with_algorithm=fields.get("disagrees_with_algorithm"))
        db.commit()
    return inv


def add_note(db: Session, inv: Investigation, user: User, body: str, note_type: str, refs: list[int]) -> InvestigationNote:
    if refs:
        found = db.scalar(select(func.count(Transaction.id)).where(Transaction.id.in_(refs), Transaction.dataset_id == inv.dataset_id))
        if found != len(set(refs)):
            raise ValueError("Referenced transactions must exist in the investigation's dataset")
    n = InvestigationNote(investigation_id=inv.id, author_id=user.id, body=body, note_type=note_type, transaction_refs=refs)
    db.add(n)
    inv.updated_at = now()
    db.flush()
    audit.record(db, user, "investigation.note_added", "investigation", inv.id, note_id=n.id, note_type=note_type)
    db.commit()
    return n


def edit_note(db: Session, n: InvestigationNote, user: User, body: str) -> InvestigationNote:
    if n.author_id != user.id and user.role.name != "admin":
        raise PermissionError("You can only edit your own notes")
    audit.record(db, user, "investigation.note_edited", "investigation", n.investigation_id, note_id=n.id,
                 previous_body=n.body)
    n.body, n.edited_at = body, now()
    db.commit()
    return n
