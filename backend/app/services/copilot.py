"""Investigation Copilot. Answers are assembled from database records only, and every fact
cites the transaction, evidence or alert it came from. An LLM, when configured, may only
rephrase the retrieved facts; its output is rejected if it cites anything not retrieved.
The copilot never recommends blocking, reporting or accusing anyone."""
import json
import logging
import re

import httpx
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Account, Alert, AlertEvidence, Investigation, Transaction
from app.services import investigation as inv_svc
from app.services.graph_engine import engine

log = logging.getLogger("traceguard.copilot")

INTENTS = [
    ("why_flagged", r"\bwhy\b|flag|reason|explain"),
    ("triggering_transactions", r"which transactions|trigger|supporting transactions"),
    ("connected_accounts", r"connected|accounts (?:in|linked|related)|network|show all accounts"),
    ("compare_activity", r"compare|previous|before|baseline|change"),
    ("shared_evidence", r"share|overlap|other alerts"),
    ("missing_info", r"missing|unknown|gap|not available"),
    ("summary", r"summar|overview|reviewer|brief"),
    ("supported", r"supported|original records|provenance|source"),
    ("history", r"history|timeline|activity"),
]
BANNED = re.compile(r"\b(block|freeze|report to (?:police|authorities)|criminal|guilty|fraudster|launder(?:er|ing) confirmed)\b", re.I)
GUARD = ("I can describe what the records show, but decisions such as blocking an account, filing a report or "
         "concluding that someone committed a crime are outside what this assistant does. Those require an "
         "authorised human reviewer using full context.")


def classify(question: str) -> str:
    q = question.lower()
    if re.search(r"should (?:we|i) (?:block|freeze|report)|is (?:he|she|they|this person) (?:a )?(?:criminal|guilty)", q):
        return "decision_request"
    for name, pattern in INTENTS:
        if re.search(pattern, q):
            return name
    return "summary"


def _fact(text: str, *cites: tuple[str, object]) -> dict:
    return {"text": text, "citations": [{"type": t, "ref": str(r)} for t, r in cites]}


def _alerts_for(db: Session, alert_id, investigation_id, account, dataset_id) -> tuple[list[Alert], str]:
    if alert_id:
        a = db.get(Alert, alert_id)
        return ([a] if a else []), f"alert {alert_id}"
    if investigation_id:
        inv = db.get(Investigation, investigation_id)
        if not inv:
            return [], f"investigation {investigation_id}"
        alerts, _, _ = inv_svc.involved(db, inv)
        return list(alerts), f"investigation {investigation_id} ({inv.title})"
    if account and dataset_id:
        pk = db.scalar(select(Account.id).where(Account.dataset_id == dataset_id, Account.external_id == account))
        if pk is None:
            return [], f"account {account}"
        latest = db.scalar(select(Alert.detection_run_id).where(Alert.dataset_id == dataset_id).order_by(Alert.detection_run_id.desc()))
        alerts = [a for a in db.scalars(select(Alert).where(Alert.dataset_id == dataset_id, Alert.detection_run_id == latest))
                  if a.primary_account_id == pk or pk in a.account_ids]
        return alerts, f"account {account}"
    return [], "nothing selected"


def retrieve(db: Session, intent: str, alerts: list[Alert], account: str | None, dataset_id: int | None) -> dict:
    facts, interpretations, missing = [], [], []
    names = inv_svc.ext_ids(db, {x for a in alerts for x in a.account_ids} | {a.primary_account_id for a in alerts})
    alert_ids = [a.id for a in alerts]
    evidence = db.scalars(select(AlertEvidence).where(AlertEvidence.alert_id.in_(alert_ids))).all() if alert_ids else []
    tx_ids = sorted({e.transaction_id for e in evidence if e.transaction_id})
    txs = db.scalars(select(Transaction).where(Transaction.id.in_(tx_ids)).order_by(Transaction.timestamp)).all() if tx_ids else []
    names |= inv_svc.ext_ids(db, {t.from_account_id for t in txs} | {t.to_account_id for t in txs})

    if intent in ("why_flagged", "summary", "supported"):
        for a in alerts:
            facts.append(_fact(f"Alert {a.id} ({a.title}) has priority {a.priority} (score {a.priority_score:.1f}; severity "
                               f"{a.severity_score:.0f}, evidence {a.evidence_score:.0f}, completeness {a.completeness_score:.0f}).",
                               ("alert", a.id)))
            for r in a.triggered_rules:
                ev = next((e for e in evidence if e.alert_id == a.id and e.rule_key == r["rule_key"] and e.transaction_id is None), None)
                tag = " (context only — not sufficient on its own)" if r["context_only"] else ""
                facts.append(_fact(f"{r['name']} v{r['version']}{tag}: {r['explanation']}",
                                   ("alert", a.id), *([("evidence", ev.id)] if ev else [])))
        if alerts:
            interpretations.append("These indicators describe statistical and structural patterns. They are consistent with "
                                   "several legitimate explanations, listed on each alert, and do not establish intent.")
    if intent in ("triggering_transactions", "supported", "history", "summary"):
        for t in txs[:40]:
            facts.append(_fact(f"{t.transaction_id}: {names.get(t.from_account_id)} → {names.get(t.to_account_id)}, "
                               f"{t.amount} {t.currency}, {t.timestamp.isoformat()}, channel {t.channel or 'unknown'}, "
                               f"source record {t.source_record_id or 'n/a'}.", ("transaction", t.transaction_id)))
        if len(txs) > 40:
            facts.append(_fact(f"{len(txs) - 40} further supporting transactions are listed on the alert pages.",
                               *[("alert", i) for i in alert_ids]))
    if intent == "connected_accounts":
        flagged = sorted({names.get(x) for a in alerts for x in a.account_ids})
        others = sorted({names.get(t.from_account_id) for t in txs} | {names.get(t.to_account_id) for t in txs})
        facts.append(_fact(f"Accounts flagged by the rules: {', '.join(flagged) or 'none'}.", *[("alert", i) for i in alert_ids]))
        facts.append(_fact(f"All accounts appearing in supporting transactions: {', '.join(x for x in others if x) or 'none'}.",
                           *[("transaction", t.transaction_id) for t in txs[:10]]))
        interpretations.append("Appearing in a supporting transaction (for example as a sender into a collection account) "
                               "does not mean an account is involved in anything improper.")
    if intent == "compare_activity" and dataset_id and (account or alerts):
        b = engine.load(db, dataset_id)
        pk = b.pk(account) if account else alerts[0].primary_account_id
        if pk is not None:
            tx = b.tx[((b.tx.src == pk) | (b.tx.dst == pk)) & (b.tx.status == "completed")]
            end = b.tx.ts.max()
            cur = tx[tx.ts > end - pd.Timedelta(days=30)]
            prev = tx[(tx.ts <= end - pd.Timedelta(days=30)) & (tx.ts > end - pd.Timedelta(days=120))]
            facts.append(_fact(f"Account {b.ext(pk)}: {len(cur)} transactions in the last 30 days of the dataset versus "
                               f"{len(prev)} in the 90 days before ({len(prev) / 3:.1f} per 30 days on average).",
                               *[("transaction", x) for x in cur.transaction_id.head(5)]))
            cp_cur = set(cur.src) | set(cur.dst)
            cp_prev = set(prev.src) | set(prev.dst)
            facts.append(_fact(f"Distinct counterparties: {len(cp_cur - {pk})} recently versus {len(cp_prev - {pk})} before; "
                               f"{len((cp_cur - cp_prev) - {pk})} are new.", *[("transaction", x) for x in cur.transaction_id.head(3)]))
            interpretations.append("A change against the account's own history is a statistical deviation, not verified wrongdoing.")
    if intent == "shared_evidence":
        for a in alerts:
            detail = inv_svc.alert_detail(db, a)
            for r in detail["related_alerts"]:
                facts.append(_fact(f"Alert {a.id} shares accounts {', '.join(r['shared_accounts'])} with alert {r['alert_id']} ({r['title']}).",
                                   ("alert", a.id), ("alert", r["alert_id"])))
        if not facts:
            facts.append(_fact("No other alert in the same detection run shares flagged accounts.", *[("alert", i) for i in alert_ids]))
    if intent in ("missing_info", "summary", "why_flagged"):
        for a in alerts:
            missing.extend(a.missing_information)
    if not alerts:
        missing.append("No alert, investigation or flagged account was selected or found, so there is no evidence to cite.")
    return {"facts": facts, "interpretations": interpretations, "missing": list(dict.fromkeys(missing))}


def _render(r: dict, scope: str) -> str:
    lines = [f"**Scope:** {scope}", "", "**What the records show**"]
    lines += [f"- {f['text']} [{', '.join(c['type'] + ':' + c['ref'] for c in f['citations'])}]" for f in r["facts"]] or ["- No matching records."]
    if r["interpretations"]:
        lines += ["", "**Interpretation (not established fact)**"] + [f"- {x}" for x in r["interpretations"]]
    if r["missing"]:
        lines += ["", "**Missing information**"] + [f"- {x}" for x in r["missing"]]
    return "\n".join(lines)


def _llm(question: str, retrieved: dict, scope: str) -> str | None:
    s = get_settings()
    if not s.llm_api_key or not s.llm_model or not s.llm_allow_data_egress:
        return None
    system = ("You assist financial-crime analysts. Use ONLY the JSON facts provided. Cite every statement with the "
              "bracketed citations exactly as given (e.g. [transaction:SIM1-0000003]). Separate facts from interpretation. "
              "List missing information. Never recommend blocking, freezing, reporting or accusing anyone, and never "
              "state or imply criminal intent.")
    try:
        r = httpx.post("https://api.anthropic.com/v1/messages", timeout=40, headers={
            "x-api-key": s.llm_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": s.llm_model, "max_tokens": 1200, "system": system, "messages": [{"role": "user", "content":
                  f"Question: {question}\nScope: {scope}\nFacts JSON:\n{json.dumps(retrieved, default=str)}"}]})
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
    except (httpx.HTTPError, ValueError) as e:
        log.warning("copilot LLM unavailable, falling back to retrieval mode: %s", type(e).__name__)
        return None
    allowed = {f"{c['type']}:{c['ref']}" for f in retrieved["facts"] for c in f["citations"]}
    cited = set(re.findall(r"\[([a-z]+:[^\]\s,]+)", text))
    if not cited or not cited <= allowed or BANNED.search(text):
        log.warning("copilot LLM answer rejected (uncited, unknown citation or disallowed language)")
        return None
    return text


def answer(db: Session, question: str, alert_id=None, investigation_id=None, account=None, dataset_id=None) -> dict:
    intent = classify(question)
    if intent == "decision_request":
        return {"intent": intent, "mode": "guardrail", "answer": GUARD, "facts": [], "interpretations": [], "missing": []}
    alerts, scope = _alerts_for(db, alert_id, investigation_id, account, dataset_id)
    if alerts and not dataset_id:
        dataset_id = alerts[0].dataset_id
    retrieved = retrieve(db, intent, alerts, account, dataset_id)
    text = _llm(question, retrieved, scope)
    return {"intent": intent, "mode": "llm" if text else "retrieval", "scope": scope,
            "answer": text or _render(retrieved, scope), **retrieved,
            "notice": "Answers are generated from stored records only. They support, and do not replace, analyst judgement."}
