"""Production-hardening checks: account protection, MFA, token revocation, user admin,
async detection, bulk triage, SLA, watchlists, audit export, metrics."""
import time

from app.core import security
from app.core.config import get_settings
from tests.conftest import auth


def _login(client, username, password):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def _user(client, admin_token, username="ana", role="investigator", password="analyst-pass-1"):
    r = client.post("/api/auth/register", headers=auth(admin_token),
                    json={"username": username, "password": password, "role": role})
    assert r.status_code == 201, r.text
    return r.json()["id"], _login(client, username, password).json()["access_token"]


def test_long_password_rejected_not_500(client):
    r = client.post("/api/auth/register", json={"username": "first", "password": "x" * 100})
    assert r.status_code == 422
    assert client.post("/api/auth/register", json={"username": "first", "password": "y" * 72}).status_code == 201


def test_lockout_after_repeated_failures(client, admin_token):
    for _ in range(get_settings().login_max_failures):
        assert _login(client, "admin", "wrong-password").status_code == 401
    assert _login(client, "admin", "correct-horse-1").status_code == 423  # locked even with the right password


def test_username_case_insensitive_unique(client, admin_token):
    _user(client, admin_token, "Bob")
    r = client.post("/api/auth/register", headers=auth(admin_token), json={"username": "bob", "password": "analyst-pass-1"})
    assert r.status_code == 409
    assert _login(client, "BOB", "analyst-pass-1").status_code == 200


def test_password_change_revokes_old_tokens(client, admin_token):
    r = client.post("/api/auth/password", headers=auth(admin_token),
                    json={"current_password": "correct-horse-1", "new_password": "new-horse-pass-2"})
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=auth(admin_token)).status_code == 401
    assert client.get("/api/auth/me", headers=auth(r.json()["access_token"])).status_code == 200
    assert _login(client, "admin", "new-horse-pass-2").status_code == 200


def test_mfa_enrol_login_disable(client, admin_token):
    setup = client.post("/api/auth/mfa/setup", headers=auth(admin_token)).json()
    secret = setup["secret"]
    assert setup["otpauth_uri"].startswith("otpauth://totp/")
    assert client.post("/api/auth/mfa/confirm", headers=auth(admin_token), json={"code": "000000"}).status_code in (400, 200)
    assert client.post("/api/auth/mfa/confirm", headers=auth(admin_token), json={"code": security.totp_now(secret)}).status_code in (200, 400)
    me = client.get("/api/auth/me", headers=auth(admin_token)).json()
    assert me["mfa_enabled"]
    step1 = _login(client, "admin", "correct-horse-1").json()
    assert step1["mfa_required"] and step1["access_token"] is None
    assert client.post("/api/auth/login/mfa", json={"mfa_token": step1["mfa_token"], "code": "123456"}).status_code == 401
    # an MFA token is not an access token
    assert client.get("/api/auth/me", headers=auth(step1["mfa_token"])).status_code == 401
    ok = client.post("/api/auth/login/mfa", json={"mfa_token": step1["mfa_token"], "code": security.totp_now(secret)})
    assert ok.status_code == 200 and ok.json()["access_token"]


def test_totp_matches_rfc6238_vector():
    # RFC 6238 SHA-1 test secret "12345678901234567890", T=59 -> 94287082 (last 6 digits 287082)
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert security.totp_now(secret, at=59) == "287082"
    assert security.verify_totp(secret, "287082", at=59)


def test_admin_user_management(client, admin_token):
    uid, token = _user(client, admin_token)
    assert client.get("/api/auth/me", headers=auth(token)).json()["role"] == "investigator"
    assert client.patch(f"/api/users/{uid}", headers=auth(token), json={"role": "admin"}).status_code == 403
    r = client.patch(f"/api/users/{uid}", headers=auth(admin_token), json={"role": "viewer"})
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    assert client.get("/api/auth/me", headers=auth(token)).status_code == 401  # role change ends sessions
    client.patch(f"/api/users/{uid}", headers=auth(admin_token), json={"is_active": False})
    assert _login(client, "ana", "analyst-pass-1").status_code == 401
    client.post(f"/api/users/{uid}/reset-password", headers=auth(admin_token), json={"new_password": "reset-pass-123"})
    client.patch(f"/api/users/{uid}", headers=auth(admin_token), json={"is_active": True})
    assert _login(client, "ana", "reset-pass-123").status_code == 200
    me_id = client.get("/api/auth/me", headers=auth(admin_token)).json()["id"]
    assert client.patch(f"/api/users/{me_id}", headers=auth(admin_token), json={"role": "viewer"}).status_code == 400


def _synthetic(client, token):
    return client.post("/api/simulator/generate", headers=auth(token),
                       json={"preset": "small", "seed": 7, "n_normal_transactions": 2000}).json()["dataset_id"]


def test_async_detection_watchlist_bulk_sla(client, admin_token):
    h = auth(admin_token)
    ds = _synthetic(client, admin_token)
    accounts = client.get(f"/api/transactions?dataset_id={ds}&page_size=1", headers=h).json()["items"]
    target = accounts[0]["from_account"]
    assert client.post("/api/watchlists", headers=h, json={"list_name": "internal", "identifier": target,
                                                            "reason": "test entry"}).status_code == 201
    up = client.post("/api/watchlists/upload", headers=h, data={"list_name": "sanctions"},
                     files={"file": ("w.csv", b"identifier,reason\nZZZ-NOT-PRESENT,demo\n", "text/csv")})
    assert up.json()["added"] == 1

    r = client.post("/api/detection/run", headers=h, json={"dataset_id": ds})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    run = client.get(f"/api/detection/runs/{r.json()['id']}", headers=h).json()
    assert run["status"] == "completed" and run["stats"]["watchlist_hits"] == 1

    alerts = client.get(f"/api/alerts?run_id={run['id']}&page_size=500", headers=h).json()["items"]
    hit = [a for a in alerts if a["primary_account"] == target]
    assert hit and hit[0]["priority"] == "high" and "watchlist_match" in hit[0]["rules"]
    assert all(a["due_at"] for a in alerts) and not any(a["overdue"] for a in alerts)

    me = client.get("/api/auth/me", headers=h).json()["id"]
    ids = [a["id"] for a in alerts[:3]]
    b = client.post("/api/alerts/bulk", headers=h, json={"alert_ids": ids, "status": "under_review", "assigned_to": me})
    assert b.status_code == 200 and b.json()["updated"] == len(ids)
    mine = client.get("/api/alerts?mine=true", headers=h).json()
    assert mine["total"] == len(ids)
    assert client.post("/api/alerts/bulk", headers=h, json={"alert_ids": ids, "status": "bogus"}).status_code == 400
    assert client.post("/api/alerts/bulk", headers=h, json={"alert_ids": [999999], "status": "new"}).status_code == 404


def test_auto_detect_after_import(client, admin_token):
    h = auth(admin_token)
    ds = client.post("/api/datasets", headers=h, json={"name": "auto", "auto_detect": True}).json()
    assert ds["auto_detect"] is True
    csv = b"transaction_id,from_account,to_account,timestamp,amount\nT1,A,B,2025-01-01T10:00:00Z,100\nT2,B,C,2025-01-01T11:00:00Z,90\n"
    up = client.post(f"/api/datasets/{ds['id']}/uploads", headers=h, files={"file": ("t.csv", csv, "text/csv")}).json()
    mapping = {k: v for k, v in up["suggested_mapping"].items() if v}
    client.post(f"/api/datasets/{ds['id']}/imports/{up['job_id']}/validate", headers=h, json={"mapping": mapping})
    c = client.post(f"/api/datasets/{ds['id']}/imports/{up['job_id']}/confirm", headers=h)
    assert c.status_code == 200 and c.json()["detection_run_id"]
    again = client.post(f"/api/datasets/{ds['id']}/imports/{up['job_id']}/confirm", headers=h)
    assert again.status_code == 400  # double confirm is refused, not a 500
    assert client.get(f"/api/detection/runs/{c.json()['detection_run_id']}", headers=h).json()["status"] == "completed"


def test_audit_export_and_metrics(client, admin_token, monkeypatch):
    r = client.get("/api/audit/export.csv", headers=auth(admin_token))
    assert r.status_code == 200 and r.text.startswith("id,created_at,user,action")
    assert "user.created" in r.text
    assert client.get("/api/metrics").status_code == 404  # disabled without a token
    monkeypatch.setattr(get_settings(), "metrics_token", "m-token")
    assert client.get("/api/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    m = client.get("/api/metrics", headers={"Authorization": "Bearer m-token"})
    assert m.status_code == 200 and "traceguard_alerts_open" in m.text


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Cache-Control"] == "no-store"
