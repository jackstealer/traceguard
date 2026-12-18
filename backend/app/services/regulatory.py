"""Draft regulatory filings from a concluded investigation.

Two regimes are supported: India's FIU-IND Suspicious Transaction Report (STR) and the US FinCEN
Suspicious Activity Report (SAR). The output is a structured, pre-filled DRAFT organised the way each
form is organised, with a generated narrative and a checklist of fields only the institution can fill
(KYC identity data, branch details, officer sign-off). It is not an e-filing submission file: a
compliance officer reviews it and transcribes or maps it into FINnet / BSA E-Filing."""
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.config import get_settings

TODO = "TO BE COMPLETED BY REPORTING ENTITY"

# TraceGuard indicator -> wording used on each form.
FIU_GROUNDS = {
    "fan_in": "Funds received from many unrelated parties in a short period",
    "fan_out": "Funds dispersed to many parties in a short period",
    "pass_through": "Account used as a conduit: funds moved out shortly after arrival",
    "chain": "Layering through a chain of accounts",
    "cycle": "Circular movement of funds returning to the originator",
    "repeated_pair": "Repeated transfers between the same parties without apparent purpose",
    "velocity_spike": "Sudden increase in transaction frequency inconsistent with the profile",
    "dormant_reactivation": "Dormant account suddenly reactivated with high-value activity",
    "counterparty_surge": "Sudden surge in new counterparties",
    "shared_device": "Multiple accounts operated from the same device",
    "new_connection_bridge": "New account linking otherwise separate groups of accounts",
    "isolation_forest": "Activity statistically unusual for the customer population",
    "watchlist": "Party matches an internal or external watchlist",
}
SAR_CATEGORIES = {
    "fan_in": "Money Laundering - Suspicious funds transfers (funnel account activity)",
    "fan_out": "Money Laundering - Suspicious funds transfers",
    "pass_through": "Money Laundering - Transaction with no apparent economic, business, or lawful purpose",
    "chain": "Money Laundering - Suspicious funds transfers (layering)",
    "cycle": "Money Laundering - Transaction with no apparent economic, business, or lawful purpose",
    "repeated_pair": "Money Laundering - Transaction with no apparent economic, business, or lawful purpose",
    "velocity_spike": "Other suspicious activities - Unusual use of account",
    "dormant_reactivation": "Other suspicious activities - Unusual use of account",
    "counterparty_surge": "Other suspicious activities - Unusual use of account",
    "shared_device": "Other suspicious activities - Suspicious use of multiple accounts",
    "new_connection_bridge": "Other suspicious activities - Suspicious use of multiple accounts",
    "isolation_forest": "Other suspicious activities - Other (statistically anomalous activity)",
    "watchlist": "Other suspicious activities - Other (watchlist match)",
}


def _indicators(p: dict) -> list[str]:
    found: list[str] = []
    for a in p["automated_findings"]["alerts"]:
        for tr in a.get("triggered_rules") or []:
            text = " ".join(str(tr.get(k, "")) for k in ("rule_type", "rule_key", "category")).lower()
            for key in FIU_GROUNDS:
                if key in text and key not in found:
                    found.append(key)
        if a.get("category") == "watchlist" and "watchlist" not in found:
            found.append("watchlist")
    return found


def _totals(txs: list[dict]) -> dict[str, str]:
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for t in txs:
        sums[t.get("currency") or "?"] += Decimal(str(t.get("amount") or 0))
    return {c: f"{v:.2f}" for c, v in sorted(sums.items())}


def _working_days_after(start: datetime, days: int) -> datetime:
    d = start
    while days:
        d += timedelta(days=1)
        if d.weekday() < 5:
            days -= 1
    return d


def narrative(p: dict, indicators: list[str]) -> str:
    s, period, hr = p["summary"], p["period"], p["human_review"]
    txs = p["automated_findings"]["transactions"]
    flagged = [a["account"] for a in p["accounts"] if a.get("flagged")]
    totals = ", ".join(f"{c} {v}" for c, v in _totals(txs).items()) or "none recorded"
    parts = [
        f"This report concerns investigation #{p['report']['investigation_id']} ('{s['title']}'). "
        f"Transaction monitoring flagged {len(flagged)} account(s) ({', '.join(flagged[:20])}"
        f"{', ...' if len(flagged) > 20 else ''}) in dataset '{p['dataset']['name']}'.",
        f"The reviewed activity runs from {period['from'] or 'unknown'} to {period['to'] or 'unknown'} and comprises "
        f"{len(txs)} transaction(s) totalling {totals} across {s['connected_accounts']} connected account(s).",
    ]
    if indicators:
        parts.append("Grounds for suspicion: " + "; ".join(FIU_GROUNDS[i] for i in indicators) + ".")
    for a in p["automated_findings"]["alerts"][:10]:
        parts.append(f"Alert #{a['id']} ({a.get('priority')} priority): {a.get('title')}.")
        alt = a.get("alternative_explanations") or []
        if alt:
            parts.append("Alternative explanations considered: " + "; ".join(str(x) for x in alt[:3]) + ".")
    if hr.get("reasoning"):
        parts.append(f"Analyst assessment ({hr.get('concluded_by') or 'reviewer'}): {hr['reasoning']}")
    notes = [n.get("body") for n in p.get("analyst_notes") or [] if n.get("body")]
    if notes:
        parts.append("Investigator observations: " + " ".join(notes[:5]))
    parts.append("Customer identity, occupation, stated source of funds and any prior filings must be added from "
                 "the institution's KYC records before filing.")
    return "\n\n".join(parts)


def _entity() -> dict:
    s = get_settings()
    return {"name": s.reporting_entity_name or TODO, "id": s.reporting_entity_id or TODO,
            "country": s.reporting_entity_country or TODO}


def _officer() -> dict:
    s = get_settings()
    return {"name": s.principal_officer_name or TODO, "email": s.principal_officer_email or TODO,
            "phone": s.principal_officer_phone or TODO}


def _checklist(doc: dict) -> list[str]:
    missing = []

    def walk(node, path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif node == TODO:
            missing.append(path)
    walk(doc)
    return missing


def build(p: dict, regime: str) -> dict:
    indicators = _indicators(p)
    txs = p["automated_findings"]["transactions"]
    flagged = {a["account"] for a in p["accounts"] if a.get("flagged")}
    hr = p["human_review"]
    now = datetime.now(UTC)
    warnings = []
    if hr.get("conclusion") != "warrants_escalation":
        warnings.append("The investigation is not concluded as 'warrants_escalation'. Filing drafts are normally "
                        "prepared only once suspicion is established.")
    base = {"draft": True, "generated_at": now.isoformat(), "generated_by": p["report"]["generated_by"],
            "source": {"investigation_id": p["report"]["investigation_id"], "dataset": p["dataset"],
                       "report_version": p["report"]["report_version"]},
            "warnings": warnings}
    if regime == "fiu_ind_str":
        concluded = datetime.fromisoformat(hr["concluded_at"]) if hr.get("concluded_at") else now
        doc = {
            **base, "regime": "FIU-IND Suspicious Transaction Report (STR) - draft",
            "filing_guidance": "Submit through FINnet within 7 working days of concluding that the transactions are "
                               "suspicious (PML Rules, Rule 8). Indicative due date: "
                               f"{_working_days_after(concluded, 7).date().isoformat()}.",
            "report": {"report_type": "STR", "report_reference": f"TG-STR-{p['report']['investigation_id']}-v{p['report']['report_version']}",
                       "report_date": now.date().isoformat(), "replacement_of": None},
            "reporting_entity": _entity(), "principal_officer": _officer(),
            "suspicion": {"grounds_of_suspicion": narrative(p, indicators),
                          "suspicion_indicators": [FIU_GROUNDS[i] for i in indicators],
                          "detected_by": "Automated transaction monitoring (TraceGuard) with analyst review",
                          "period_from": p["period"]["from"], "period_to": p["period"]["to"],
                          "total_amount_by_currency": _totals(txs)},
            "accounts": [{"account_number": a["account"], "flagged": bool(a.get("flagged")), "account_holder": TODO,
                          "branch": TODO, "account_type": TODO} for a in p["accounts"]],
            "transactions": [{"transaction_reference": t["transaction_id"], "date": t["timestamp"],
                              "account_number": t["from_account"], "counterparty_account": t["to_account"],
                              "debit_credit": "D" if t["from_account"] in flagged else "C",
                              "amount": t["amount"], "currency": t["currency"], "mode": t.get("channel") or "Other"}
                             for t in txs],
            "individuals_and_entities": [{"linked_account": acc, "name": TODO, "pan_or_id": TODO, "address": TODO,
                                          "date_of_birth_or_incorporation": TODO} for acc in sorted(flagged)],
        }
    elif regime == "fincen_sar":
        first = min((a.get("created_at") for a in p["automated_findings"]["alerts"] if a.get("created_at")), default=None)
        detected = datetime.fromisoformat(first) if first else now
        doc = {
            **base, "regime": "FinCEN Suspicious Activity Report (SAR) - draft",
            "filing_guidance": "File through BSA E-Filing no later than 30 calendar days after initial detection of facts "
                               "that may constitute a basis for filing (60 days if no suspect is identified). Indicative "
                               f"due date from first alert: {(detected + timedelta(days=30)).date().isoformat()}.",
            "type_of_filing": "Initial report",
            "part_I_subject_information": [{"linked_account": acc, "subject_name": TODO, "tin": TODO, "address": TODO,
                                            "date_of_birth": TODO, "relationship_to_institution": TODO}
                                           for acc in sorted(flagged)],
            "part_II_suspicious_activity": {
                "date_range": {"from": p["period"]["from"], "to": p["period"]["to"]},
                "amount_involved": _totals(txs),
                "categories": sorted({SAR_CATEGORIES[i] for i in indicators}),
                "product_or_channel_types": sorted({t.get("channel") for t in txs if t.get("channel")}),
                "accounts_involved": sorted(flagged)},
            "part_III_institution_where_activity_occurred": {**_entity(), "branch_address": TODO, "primary_federal_regulator": TODO},
            "part_IV_filing_institution_contact": {**_entity(), "contact_office": TODO, "contact": _officer()},
            "part_V_narrative": narrative(p, indicators),
            "supporting_transactions": txs,
        }
    else:
        raise ValueError(f"Unknown regime '{regime}'")
    doc["fields_to_complete"] = _checklist(doc)
    return doc
