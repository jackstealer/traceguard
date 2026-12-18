"""Investigation reports. Content comes only from stored records; automated findings and human
conclusions are kept in separate sections."""
import csv
import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path

import networkx as nx
from reportlab.graphics.shapes import Circle, Drawing, Line, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Dataset, GeneratedReport, Investigation, User
from app.services import audit
from app.services import investigation as inv_svc
from app.services.workflow_safety import safe_cell

LIMITATIONS = [
    "Alerts are produced by automated rules and statistical models. They are analytical leads, not findings of wrongdoing.",
    "Scores rank leads for review; they are not probabilities that any person or account is involved in crime.",
    "The dataset may be incomplete. Customer due-diligence, occupation and declared-income information is not available.",
    "Shared devices or identifiers are context only and have common legitimate explanations.",
    "If the dataset is synthetic, nothing in this report concerns real people or accounts.",
    "This report does not constitute a suspicious transaction report or a regulatory filing.",
]


def build_payload(db: Session, inv: Investigation, version: int, user: User) -> dict:
    d = inv_svc.investigation_detail(db, inv)
    dataset = db.get(Dataset, inv.dataset_id) if inv.dataset_id else None
    alerts = []
    for a in d["alerts"]:
        from app.models import Alert
        full = db.get(Alert, a["id"])
        alerts.append({**a, "triggered_rules": full.triggered_rules, "score_breakdown": full.score_breakdown,
                       "missing_information": full.missing_information,
                       "alternative_explanations": full.alternative_explanations})
    return {
        "report": {"title": f"Investigation report — {inv.title}", "investigation_id": inv.id, "report_version": version,
                   "generated_at": datetime.now(UTC).isoformat(), "generated_by": user.username},
        "summary": {"title": inv.title, "description": inv.description, "status": inv.status, "priority": inv.priority,
                    "assigned_to": d["assigned_to_name"], "created_at": d["created_at"], "alert_count": len(alerts),
                    "flagged_accounts": d["flagged_account_count"], "connected_accounts": d["connected_account_count"],
                    "transactions": d["transaction_count"]},
        "period": {"from": d["date_range"][0], "to": d["date_range"][1]},
        "dataset": {"id": inv.dataset_id, "name": dataset.name if dataset else None, "version": dataset.version if dataset else None,
                    "source_type": dataset.source_type if dataset else None, "deleted": inv.dataset_deleted},
        "accounts": d["accounts"],
        "automated_findings": {"alerts": alerts, "evidence": d["evidence"], "transactions": d["transactions"]},
        "analyst_notes": d["notes"],
        "human_review": {"conclusion": inv.conclusion, "reasoning": inv.conclusion_reasoning,
                         "disagrees_with_algorithm": inv.disagrees_with_algorithm, "concluded_by": d["concluded_by"],
                         "concluded_at": d["concluded_at"]},
        "limitations": LIMITATIONS,
    }


def to_json(p: dict) -> bytes:
    return json.dumps(p, indent=2, default=str).encode()


def to_csv(p: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    r = p["report"]
    w.writerow(["# " + r["title"]])
    w.writerow(["# report_version", r["report_version"], "generated_at", r["generated_at"], "generated_by", r["generated_by"]])
    w.writerow(["# dataset", p["dataset"]["id"], safe_cell(p["dataset"]["name"]), "period", p["period"]["from"], p["period"]["to"]])
    w.writerow([])
    w.writerow(["section", "alert_id", "title", "priority", "priority_score", "severity", "evidence", "completeness", "rules"])
    for a in p["automated_findings"]["alerts"]:
        w.writerow(["alert", a["id"], safe_cell(a["title"]), a["priority"], a["priority_score"], a["severity_score"],
                    a["evidence_score"], a["completeness_score"], "|".join(a["rules"])])
    w.writerow([])
    w.writerow(["section", "transaction_id", "from", "to", "timestamp_utc", "amount", "currency", "channel", "status", "source_record_id"])
    for t in p["automated_findings"]["transactions"]:
        w.writerow(["transaction", safe_cell(t["transaction_id"]), safe_cell(t["from_account"]), safe_cell(t["to_account"]),
                    t["timestamp"], t["amount"], t["currency"], t["channel"], t["status"], safe_cell(t["source_record_id"])])
    w.writerow([])
    w.writerow(["section", "evidence_id", "alert_id", "rule", "rule_version", "transaction_db_id", "account", "reason"])
    for e in p["automated_findings"]["evidence"]:
        w.writerow(["evidence", e["id"], e["alert_id"], e["rule_key"], e["rule_version"], e["transaction_id"], safe_cell(e["account"]), safe_cell(e["reason"])])
    w.writerow([])
    w.writerow(["section", "author", "type", "created_at", "note"])
    for n in p["analyst_notes"]:
        w.writerow(["note", n["author"], n["note_type"], n["created_at"], safe_cell(n["body"])])
    h = p["human_review"]
    w.writerow([])
    w.writerow(["human_review", "conclusion", h["conclusion"], "disagrees_with_algorithm", h["disagrees_with_algorithm"],
                "reasoning", safe_cell(h["reasoning"])])
    for lim in p["limitations"]:
        w.writerow(["limitation", lim])
    return buf.getvalue().encode()


def _graph_drawing(p: dict, width=170 * mm, height=110 * mm) -> Drawing | None:
    tx = p["automated_findings"]["transactions"]
    if not tx:
        return None
    g = nx.DiGraph()
    for t in tx:
        g.add_edge(t["from_account"], t["to_account"])
    pos = nx.spring_layout(g, seed=0)
    flagged = {a["account"] for a in p["accounts"] if a["flagged"]}
    xs, ys = [v[0] for v in pos.values()], [v[1] for v in pos.values()]
    sx = lambda x: 15 + (x - min(xs)) / ((max(xs) - min(xs)) or 1) * (width - 30)  # noqa: E731
    sy = lambda y: 15 + (y - min(ys)) / ((max(ys) - min(ys)) or 1) * (height - 30)  # noqa: E731
    dr = Drawing(width, height)
    for u, v in g.edges():
        dr.add(Line(sx(pos[u][0]), sy(pos[u][1]), sx(pos[v][0]), sy(pos[v][1]), strokeColor=colors.HexColor("#94a3b8"), strokeWidth=0.6))
    for n, (x, y) in pos.items():
        dr.add(Circle(sx(x), sy(y), 4 if n in flagged else 2.5,
                      fillColor=colors.HexColor("#d97706" if n in flagged else "#2563eb"), strokeColor=None))
        if len(g) <= 40:
            dr.add(String(sx(x) + 5, sy(y) + 3, str(n), fontSize=5, fillColor=colors.HexColor("#334155")))
    return dr


def to_pdf(p: dict) -> bytes:
    buf = io.BytesIO()
    ss = getSampleStyleSheet()
    small = ss["BodyText"].clone("small", fontSize=7.5, leading=9)
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=p["report"]["title"])
    esc = lambda s: (str(s) if s is not None else "—").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    r, s = p["report"], p["summary"]
    story = [Paragraph(esc(r["title"]), ss["Title"]),
             Paragraph(f"Report version {r['report_version']} · generated {esc(r['generated_at'])} by {esc(r['generated_by'])}", small),
             Spacer(1, 6),
             Paragraph("<b>Important:</b> automated findings below are analytical leads requiring human review. "
                       "They do not establish wrongdoing or intent.", small), Spacer(1, 8),
             Paragraph("1. Investigation summary", ss["Heading2"])]
    tbl = lambda rows, widths=None: Table(rows, colWidths=widths, style=TableStyle([  # noqa: E731
        ("FONTSIZE", (0, 0), (-1, -1), 7), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(tbl([["Field", "Value"], ["Title", esc(s["title"])], ["Status", s["status"]], ["Priority", s["priority"]],
                      ["Assigned to", esc(s["assigned_to"])], ["Created", s["created_at"]], ["Alerts", s["alert_count"]],
                      ["Flagged / connected accounts", f"{s['flagged_accounts']} / {s['connected_accounts']}"],
                      ["Related transactions", s["transactions"]]], [60 * mm, 110 * mm]))
    story += [Paragraph("2. Time period and dataset", ss["Heading2"]),
              Paragraph(f"Period: {esc(p['period']['from'])} to {esc(p['period']['to'])} (UTC). Dataset #{p['dataset']['id']} "
                        f"“{esc(p['dataset']['name'])}”, version {p['dataset']['version']}, source: {esc(p['dataset']['source_type'])}.", small),
              Paragraph("3. Related accounts", ss["Heading2"]),
              Paragraph(", ".join(f"<b>{esc(a['account'])}</b>" if a["flagged"] else esc(a["account"]) for a in p["accounts"]) +
                        " (bold = flagged by rules)", small),
              Paragraph("4. Network visualization", ss["Heading2"])]
    drawing = _graph_drawing(p)
    story.append(drawing if drawing else Paragraph("No supporting transactions to draw.", small))
    story += [Paragraph("Orange = accounts flagged by rules; blue = other accounts in supporting transactions.", small),
              PageBreak(), Paragraph("5. Automated findings — rules triggered and score breakdown", ss["Heading2"])]
    for a in p["automated_findings"]["alerts"]:
        story.append(Paragraph(f"<b>Alert {a['id']}</b>: {esc(a['title'])} — priority {a['priority']} "
                               f"(score {a['priority_score']}; severity {a['severity_score']}, evidence {a['evidence_score']}, "
                               f"completeness {a['completeness_score']}); status {a['status']}", small))
        rows = [["Rule", "Version", "Context only", "Explanation"]] + [
            [esc(t["name"]), t["version"], "yes" if t["context_only"] else "no", Paragraph(esc(t["explanation"]), small)]
            for t in a["triggered_rules"]]
        story += [tbl(rows, [45 * mm, 14 * mm, 18 * mm, 93 * mm]), Spacer(1, 3)]
        if a["missing_information"]:
            story.append(Paragraph("Missing information: " + esc("; ".join(a["missing_information"])), small))
        if a["alternative_explanations"]:
            story.append(Paragraph("Possible alternative explanations: " + esc("; ".join(a["alternative_explanations"])), small))
        story.append(Spacer(1, 6))
    story.append(Paragraph("6. Related transactions", ss["Heading2"]))
    tx_rows = [["Transaction", "From", "To", "Time (UTC)", "Amount", "Channel", "Source record"]] + [
        [esc(t["transaction_id"]), esc(t["from_account"]), esc(t["to_account"]), t["timestamp"][:19], f"{t['amount']} {t['currency']}",
         esc(t["channel"]), esc(t["source_record_id"])] for t in p["automated_findings"]["transactions"][:400]]
    story.append(tbl(tx_rows))
    if len(p["automated_findings"]["transactions"]) > 400:
        story.append(Paragraph("Transaction list truncated to 400 rows; the CSV/JSON export contains all rows.", small))
    story += [Paragraph("7. Evidence references", ss["Heading2"]),
              Paragraph(f"{len(p['automated_findings']['evidence'])} immutable evidence records. Evidence IDs: " +
                        esc(", ".join(str(e["id"]) for e in p["automated_findings"]["evidence"][:600])), small),
              PageBreak(), Paragraph("8. Analyst notes (human)", ss["Heading2"])]
    for n in p["analyst_notes"] or []:
        story.append(Paragraph(f"<b>{esc(n['author'])}</b> · {n['note_type']} · {n['created_at']}"
                               f"{' (edited)' if n['edited_at'] else ''}: {esc(n['body'])}", small))
    if not p["analyst_notes"]:
        story.append(Paragraph("No notes recorded.", small))
    h = p["human_review"]
    story += [Paragraph("9. Review outcome (human conclusion)", ss["Heading2"]),
              Paragraph(f"Conclusion: <b>{esc(h['conclusion'] or 'not yet recorded')}</b>"
                        f"{' — reviewer disagrees with the automated result' if h['disagrees_with_algorithm'] else ''}. "
                        f"Recorded by {esc(h['concluded_by'])} at {esc(h['concluded_at'])}.", small),
              Paragraph("Reasoning: " + esc(h["reasoning"]), small),
              Paragraph("10. Important limitations", ss["Heading2"])]
    story += [Paragraph("• " + esc(x), small) for x in p["limitations"]]
    doc.build(story)
    return buf.getvalue()


REGULATORY = {"str": "fiu_ind_str", "sar": "fincen_sar"}
EFILING = {"sar_xml": "fincen_sar", "str_pack": "fiu_ind_str"}  # regulator submission files


def generate(db: Session, inv: Investigation, fmt: str, user: User) -> GeneratedReport:
    version = (db.scalar(select(func.max(GeneratedReport.report_version)).where(GeneratedReport.investigation_id == inv.id)) or 0) + 1
    payload = build_payload(db, inv, version, user)
    folder = Path(get_settings().data_dir) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    if fmt in EFILING:  # schema-checked submission file; raises efiling.Incomplete before anything is stored
        from app.services import efiling
        regime = EFILING[fmt]
        content, ext = efiling.build(payload, regime, (inv.filing_data or {}).get(regime, {}))
        path = folder / f"investigation-{inv.id}-{fmt}-v{version}.{ext}"
    elif fmt in REGULATORY:  # draft STR / SAR filings, stored as JSON
        from app.services import regulatory
        content = to_json(regulatory.build(payload, REGULATORY[fmt]))
        path = folder / f"investigation-{inv.id}-{fmt}-draft-v{version}.json"
    else:
        content = {"json": to_json, "csv": to_csv, "pdf": to_pdf}[fmt](payload)
        path = folder / f"investigation-{inv.id}-v{version}.{fmt}"
    path.write_bytes(content)
    rep = GeneratedReport(investigation_id=inv.id, format=fmt, report_version=version, file_path=str(path),
                          content_hash=hashlib.sha256(content).hexdigest(), generated_by=user.id)
    db.add(rep)
    db.flush()
    audit.record(db, user, "report.generated", "investigation", inv.id, report_id=rep.id, format=fmt, version=version,
                 sha256=rep.content_hash)
    db.commit()
    return rep
