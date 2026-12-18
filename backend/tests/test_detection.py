import ast
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.db import SessionLocal
from app.models import AlertEvidence, AnalystFeedback, AuditEvent
from tests.conftest import auth

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def synthetic(client, admin_token):
    r = client.post("/api/simulator/generate", headers=auth(admin_token),
                    json={"preset": "small", "seed": 42, "n_normal_transactions": 3000})
    return r.json()["dataset_id"]


def run(client, token, ds, **kw):
    r = client.post("/api/detection/run", headers=auth(token), json={"dataset_id": ds, **kw})
    assert r.status_code == 202, r.text
    # TestClient runs background tasks before returning, so the run has finished by now.
    return client.get(f"/api/detection/runs/{r.json()['id']}", headers=auth(token)).json()


def test_detection_cannot_see_ground_truth():
    """Detection, scoring, anomaly and graph code must not import or reference ground truth."""
    for folder in ("detection", "scoring", "graph_engine"):
        for f in (APP / "services" / folder).rglob("*.py"):
            src = f.read_text(encoding="utf-8")
            assert "SimulationGroundTruth" not in src and "simulation_ground_truth" not in src, f
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.ImportFrom) and node.module:
                    assert "simulation" not in node.module and "evaluation" not in node.module, f


def test_scenario1_normal_dataset_produces_no_alerts(client, admin_token):
    r = client.post("/api/simulator/generate", headers=auth(admin_token),
                    json={"preset": "normal_only", "seed": 42, "n_normal_transactions": 4000})
    ds = r.json()["dataset_id"]
    result = run(client, admin_token, ds)
    assert result["status"] == "completed"
    assert result["stats"]["alerts"] == 0
    assert result["stats"]["findings"]["shared_device"] > 0  # context signals exist but never alert alone


def test_scenario2_and_3_alerts_explained_and_shared_device_context(client, admin_token, synthetic):
    result = run(client, admin_token, synthetic)
    assert result["stats"]["alerts"] > 5
    assert {r["rule_key"] for r in result["rule_versions"]} >= {"fan_in", "chain", "cycle"}
    alerts = client.get(f"/api/alerts?dataset_id={synthetic}&page_size=200", headers=auth(admin_token)).json()
    chain = next(a for a in alerts["items"] if "chain" in a["rules"])
    d = client.get(f"/api/alerts/{chain['id']}", headers=auth(admin_token)).json()
    assert d["transactions"] and all(t["transaction_id"].startswith("SIM42-") for t in d["transactions"])
    tx_refs = {t["transaction_id"] for t in d["transactions"]}
    assert any(ref in e["reason"] for e in d["evidence"] for ref in tx_refs)
    assert d["missing_information"] and d["alternative_explanations"]
    assert set(d["score_breakdown"]) >= {"severity_components", "evidence_components", "completeness_components"}
    # Scenario 3: benign household devices produce context findings but no alert of their own
    for a in alerts["items"]:
        assert set(a["rules"]) - {"shared_device", "statistical_outlier", "new_connection_bridge"}, a
    # fan-in collector accounts share a device: shown as context on their alert
    fan = next(a for a in alerts["items"] if "fan_in" in a["rules"])
    fd = client.get(f"/api/alerts/{fan['id']}", headers=auth(admin_token)).json()
    shared = [r for r in fd["triggered_rules"] if r["rule_key"] == "shared_device"]
    assert shared and shared[0]["context_only"]


def test_reproducible_runs_and_comparison(client, admin_token, synthetic):
    a = run(client, admin_token, synthetic)
    b = run(client, admin_token, synthetic)
    cmp = client.get(f"/api/detection/runs/compare?a={a['id']}&b={b['id']}", headers=auth(admin_token)).json()
    assert not cmp["only_in_a"] and not cmp["only_in_b"] and not cmp["rule_changes"]
    assert all(x["priority_change"] == 0 for x in cmp["in_both"])
    # Edit a rule -> new version, recorded in the next run and visible in the comparison
    r = client.put("/api/rules/fan_in", headers=auth(admin_token),
                   json={"enabled": False, "change_note": "test: disable fan-in"})
    assert r.status_code == 200 and r.json()["version"] == 2
    c = run(client, admin_token, synthetic)
    cmp2 = client.get(f"/api/detection/runs/compare?a={a['id']}&b={c['id']}", headers=auth(admin_token)).json()
    assert any(x["rule_key"] == "fan_in" for x in cmp2["rule_changes"])
    hist = client.get("/api/rules/fan_in/history", headers=auth(admin_token)).json()
    assert [h["version"] for h in hist] == [2, 1]
    bad = client.put("/api/rules/chain", headers=auth(admin_token), json={"parameters": {"nope": 1}, "change_note": "bad"})
    assert bad.status_code == 400


def test_scoped_runs(client, admin_token, synthetic):
    acc = run(client, admin_token, synthetic, scope="accounts", accounts=["LCH000-00"])
    assert acc["stats"]["alerts"] >= 1
    assert client.post("/api/detection/run", headers=auth(admin_token),
                       json={"dataset_id": synthetic, "scope": "accounts", "accounts": ["NOPE"]}).status_code == 400
    early = run(client, admin_token, synthetic, scope="date_range", date_from="2025-01-01T00:00:00Z", date_to="2025-01-20T00:00:00Z")
    assert early["stats"]["alerts"] == 0  # patterns are injected later in the period


def test_scenario6_feedback_and_audit_keep_evidence(client, admin_token, synthetic, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "four_eyes_priorities", "")  # four-eyes is covered in test_roadmap
    run(client, admin_token, synthetic)
    alert = client.get(f"/api/alerts?dataset_id={synthetic}", headers=auth(admin_token)).json()["items"][0]
    with SessionLocal() as db:
        before = [(e.id, e.reason, e.transaction_id) for e in db.scalars(select(AlertEvidence).where(AlertEvidence.alert_id == alert["id"]))]
    h = auth(admin_token)
    assert client.post(f"/api/alerts/{alert['id']}/feedback", headers=h, json={"feedback": "false_positive"}).status_code == 400
    r = client.post(f"/api/alerts/{alert['id']}/feedback", headers=h,
                    json={"feedback": "false_positive", "explanation": "Known family rent collection."})
    assert r.status_code == 201 and r.json()["user"] == "admin"
    p = client.patch(f"/api/alerts/{alert['id']}", headers=h, json={"status": "closed_false_positive", "note": "reviewed"})
    assert p.json()["status"] == "closed_false_positive"
    with SessionLocal() as db:
        after = [(e.id, e.reason, e.transaction_id) for e in db.scalars(select(AlertEvidence).where(AlertEvidence.alert_id == alert["id"]))]
        fb = db.scalars(select(AnalystFeedback).where(AnalystFeedback.alert_id == alert["id"])).one()
        actions = [e.action for e in db.scalars(select(AuditEvent).where(AuditEvent.entity_id == str(alert["id"]), AuditEvent.entity_type == "alert"))]
    assert before == after
    assert fb.created_at is not None and fb.user_id is not None
    assert "alert.feedback" in actions and "alert.updated" in actions
    log = client.get(f"/api/audit?entity_type=alert&entity_id={alert['id']}", headers=h).json()
    assert log["total"] >= 2


def test_investigation_workflow(client, admin_token, synthetic):
    run(client, admin_token, synthetic)
    h = auth(admin_token)
    groups = client.get(f"/api/alerts/groups?dataset_id={synthetic}", headers=h).json()
    items = client.get(f"/api/alerts?dataset_id={synthetic}", headers=h).json()["items"]
    ids = groups[0]["alert_ids"] if groups else [items[0]["id"]]
    inv = client.post("/api/investigations", headers=h, json={"title": "Review cluster", "alert_ids": ids}).json()
    assert inv["alerts"] and inv["transaction_count"] > 0 and inv["date_range"][0]
    assert all(a["status"] == "investigation_in_progress" for a in inv["alerts"])
    tx = inv["transactions"][0]["id"]
    n = client.post(f"/api/investigations/{inv['id']}/notes", headers=h,
                    json={"body": "Funds left within hours.", "note_type": "observation", "transaction_refs": [tx]})
    assert n.status_code == 201
    assert client.post(f"/api/investigations/{inv['id']}/notes", headers=h,
                       json={"body": "x", "transaction_refs": [999999]}).status_code == 400
    e = client.patch(f"/api/investigations/{inv['id']}/notes/{n.json()['id']}", headers=h, json={"body": "Funds left within 3 hours."})
    assert e.status_code == 200
    bad = client.patch(f"/api/investigations/{inv['id']}", headers=h, json={"conclusion": "inconclusive", "conclusion_reasoning": "short"})
    assert bad.status_code == 400
    done = client.patch(f"/api/investigations/{inv['id']}", headers=h, json={
        "conclusion": "inconclusive", "conclusion_reasoning": "Activity matches a family remittance pattern; more data needed.",
        "disagrees_with_algorithm": True, "status": "closed"}).json()
    assert done["conclusion"] == "inconclusive" and done["disagrees_with_algorithm"] and done["status"] == "closed"
    actions = {x["action"] for x in done["audit_log"]}
    assert {"investigation.created", "investigation.note_added", "investigation.note_edited", "investigation.updated"} <= actions
    g = client.get(f"/api/investigations/{inv['id']}/graph", headers=h).json()
    assert g["nodes"] and g["edges"]
    # viewers cannot open investigations
    client.post("/api/auth/register", headers=h, json={"username": "viewer2", "password": "long-enough-pw", "role": "viewer"})
    vt = client.post("/api/auth/login", json={"username": "viewer2", "password": "long-enough-pw"}).json()["access_token"]
    assert client.get(f"/api/investigations/{inv['id']}", headers=auth(vt)).status_code == 403
