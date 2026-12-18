import io
import json
import zipfile

import pytest

from app.core import ratelimit
from tests.conftest import auth


@pytest.fixture
def analysed(client, admin_token):
    h = auth(admin_token)
    g = client.post("/api/simulator/generate", headers=h, json={"preset": "small", "seed": 5, "n_normal_transactions": 3000}).json()
    run = client.post("/api/detection/run", headers=h, json={"dataset_id": g["dataset_id"]}).json()
    run = client.get(f"/api/detection/runs/{run['id']}", headers=h).json()
    return g, run


def test_overview_and_quality_monitor(client, admin_token, analysed):
    g, run = analysed
    h = auth(admin_token)
    o = client.get(f"/api/analytics/overview?dataset_id={g['dataset_id']}", headers=h).json()
    assert o["totals"]["transactions"] == g["transactions"]
    assert o["totals"]["alerts_latest_run"] == run["stats"]["alerts"] > 0
    assert o["daily_volume"] and o["weekly_flows"] and o["network_trend"] and o["alert_categories"]
    q = client.get(f"/api/analytics/quality-monitor?dataset_id={g['dataset_id']}", headers=h).json()
    assert q["alerts_total"] == run["stats"]["alerts"] and q["alerts_per_rule"] and q["drift"]["status"] == "ok"


def test_account_profile(client, admin_token, analysed):
    g, _ = analysed
    h = auth(admin_token)
    pk = client.get(f"/api/accounts/lookup?dataset_id={g['dataset_id']}&external_id=TPT000-00", headers=h).json()["id"]
    p = client.get(f"/api/accounts/{pk}/profile", headers=h).json()
    assert p["identity"]["external_id"] == "TPT000-00"
    assert p["financial"]["incoming_by_currency"]["INR"] > 0 and p["top_counterparties"]
    assert p["alerts"] and p["history"]["monthly"]
    lst = client.get(f"/api/accounts?dataset_id={g['dataset_id']}&q=TPT", headers=h).json()
    assert lst["total"] >= 1 and any(a["in_alerts"] for a in lst["items"])


def test_scenario5_replay_for_investigation_and_account(client, admin_token, analysed):
    g, _ = analysed
    h = auth(admin_token)
    alert = client.get(f"/api/alerts?dataset_id={g['dataset_id']}", headers=h).json()["items"][0]
    inv = client.post("/api/investigations", headers=h, json={"title": "Replay check", "alert_ids": [alert["id"]]}).json()
    r = client.get(f"/api/replay?investigation_id={inv['id']}", headers=h).json()
    assert r["events"] and [e["timestamp"] for e in r["events"]] == sorted(e["timestamp"] for e in r["events"])
    real = {t["transaction_id"] for t in inv["transactions"]}
    assert {e["transaction_id"] for e in r["events"]} == real
    first = r["events"][0]
    tx = client.get(f"/api/transactions/{first['id']}", headers=h).json()
    assert tx["transaction_id"] == first["transaction_id"] and tx["from_account"] == first["from_account"]
    acc = client.get(f"/api/replay?dataset_id={g['dataset_id']}&account=LCH000-00&hops=4&window_hours=48", headers=h).json()
    assert len(acc["events"]) >= 3
    ch = acc["events"][0]["channel"]
    filtered = client.get(f"/api/replay?dataset_id={g['dataset_id']}&account=LCH000-00&hops=0&channel={ch}", headers=h).json()
    assert filtered["events"] and all(e["channel"] == ch for e in filtered["events"])


def test_scenario_lab_evaluation_and_export(client, admin_token, analysed):
    g, run = analysed
    h = auth(admin_token)
    exp_id = g["experiment"]["id"]
    e1 = client.post("/api/simulator/evaluate", headers=h, json={"experiment_id": exp_id, "detection_run_id": run["id"]}).json()
    m = e1["methods"]["combined_alerts"]
    assert m["positives"] > 0 and m["precision"] > 0.5 and m["recall"] > 0.5 and m["pr_curve"]
    assert e1["methods"]["supervised_experiment"]["status"] in ("completed", "skipped")
    assert "synthetic" in e1["disclaimer"]
    e2 = client.post("/api/simulator/evaluate", headers=h, json={"experiment_id": exp_id, "detection_run_id": run["id"]}).json()
    for k in ("tp", "fp", "fn", "precision", "recall", "pr_auc"):
        assert e1["methods"]["combined_alerts"][k] == e2["methods"]["combined_alerts"][k]  # repeatable
    z = client.get(f"/api/simulator/experiments/{exp_id}/export", headers=h)
    assert z.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert {"transactions.csv", "accounts.csv", "labels_evaluation_only.csv"} <= set(names)
    tx_csv = zipfile.ZipFile(io.BytesIO(z.content)).read("transactions.csv").decode()
    assert "is_suspicious" not in tx_csv and "pattern" not in tx_csv.splitlines()[0]


def test_copilot_cites_records_and_refuses_decisions(client, admin_token, analysed):
    g, _ = analysed
    h = auth(admin_token)
    alert = client.get(f"/api/alerts?dataset_id={g['dataset_id']}", headers=h).json()["items"][0]
    r = client.post("/api/copilot/query", headers=h, json={"question": "Why was this account flagged?", "alert_id": alert["id"]}).json()
    assert r["mode"] == "retrieval" and r["intent"] == "why_flagged"
    assert r["facts"] and all(f["citations"] for f in r["facts"])
    assert r["missing"] and "Interpretation" in r["answer"]
    t = client.post("/api/copilot/query", headers=h, json={"question": "Which transactions triggered this alert?", "alert_id": alert["id"]}).json()
    detail = client.get(f"/api/alerts/{alert['id']}", headers=h).json()
    real = {x["transaction_id"] for x in detail["transactions"]}
    cited = {c["ref"] for f in t["facts"] for c in f["citations"] if c["type"] == "transaction"}
    assert cited and cited <= real  # never cites a transaction that is not in the records
    d = client.post("/api/copilot/query", headers=h, json={"question": "Should we block this account?", "alert_id": alert["id"]}).json()
    assert d["mode"] == "guardrail" and not d["facts"]


def test_reports_all_formats(client, admin_token, analysed):
    g, _ = analysed
    h = auth(admin_token)
    alert = client.get(f"/api/alerts?dataset_id={g['dataset_id']}", headers=h).json()["items"][0]
    inv = client.post("/api/investigations", headers=h, json={"title": "Report check", "alert_ids": [alert["id"]]}).json()
    client.post(f"/api/investigations/{inv['id']}/notes", headers=h, json={"body": "=cmd|' /C calc'!A0 formula test"})
    out = {}
    for fmt in ("pdf", "csv", "json"):
        r = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv["id"], "format": fmt})
        assert r.status_code == 201
        out[fmt] = r.json()
        assert client.get(f"/api/reports/{r.json()['id']}", headers=h).status_code == 200
    assert [out[f]["report_version"] for f in ("pdf", "csv", "json")] == [1, 2, 3]
    pdf = client.get(f"/api/reports/{out['pdf']['id']}", headers=h).content
    assert pdf[:4] == b"%PDF"
    csv_text = client.get(f"/api/reports/{out['csv']['id']}", headers=h).text
    assert "'=cmd" in csv_text  # formula injection neutralised
    j = json.loads(client.get(f"/api/reports/{out['json']['id']}", headers=h).content)
    assert j["automated_findings"]["transactions"] and j["limitations"] and "human_review" in j


def test_login_rate_limited(client, admin_token, monkeypatch):
    ratelimit.reset()
    now = ratelimit.time.time()  # freeze the clock: the 12 logins must not straddle a fixed-window boundary
    monkeypatch.setattr(ratelimit.time, "time", lambda: now)
    codes = [client.post("/api/auth/login", json={"username": "nobody-here", "password": "wrong-password"}).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[-1] == 429
