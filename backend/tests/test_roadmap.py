"""Roadmap features: team-based dataset access, four-eyes closure, shared rate limits, worker
heartbeats, streaming import, real-time scoring with API keys, entity resolution, STR/SAR drafts, SSO."""
import base64
import hashlib
import json
import time
import urllib.parse
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import HTTPException

from app.core import ratelimit
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import DetectionRun
from app.services.detection.runner import fail_stale_runs
from tests.conftest import auth
from tests.test_hardening import _synthetic, _user

CSV = b"transaction_id,from_account,to_account,timestamp,amount\n"


def _import(client, h, name, body: bytes, team_id=None):
    ds = client.post("/api/datasets", headers=h, json={"name": name, "team_id": team_id})
    assert ds.status_code == 201, ds.text
    ds = ds.json()
    up = client.post(f"/api/datasets/{ds['id']}/uploads", headers=h, files={"file": ("t.csv", body, "text/csv")}).json()
    mapping = {k: v for k, v in up["suggested_mapping"].items() if v}
    v = client.post(f"/api/datasets/{ds['id']}/imports/{up['job_id']}/validate", headers=h, json={"mapping": mapping}).json()
    c = client.post(f"/api/datasets/{ds['id']}/imports/{up['job_id']}/confirm", headers=h)
    assert c.status_code == 200, c.text
    return ds["id"], v, c.json()


def test_team_dataset_access(client, admin_token):
    h = auth(admin_token)
    a_id, a_tok = _user(client, admin_token, "alice", "investigator")
    b_id, b_tok = _user(client, admin_token, "bob", "investigator")
    team = client.post("/api/teams", headers=h, json={"name": "Fraud Ops"}).json()
    assert client.put(f"/api/teams/{team['id']}/members", headers=h, json={"user_ids": [a_id]}).status_code == 200
    # bob may not assign a dataset to a team he is not in
    assert client.post("/api/datasets", headers=auth(b_tok), json={"name": "x", "team_id": team["id"]}).status_code == 403
    ds, _, _ = _import(client, auth(a_tok), "private",
                       CSV + b"T1,A,B,2025-01-01T10:00:00Z,100\nT2,B,C,2025-01-01T11:00:00Z,90\n", team_id=team["id"])
    public, _, _ = _import(client, h, "public", CSV + b"P1,X,Y,2025-01-01T10:00:00Z,5\n")

    names = lambda tok: {d["name"] for d in client.get("/api/datasets", headers=auth(tok)).json()}  # noqa: E731
    assert names(a_tok) == {"private", "public"} and names(b_tok) == {"public"} and "private" in names(admin_token)
    for url in (f"/api/datasets/{ds}", f"/api/transactions?dataset_id={ds}", f"/api/graph/metrics?dataset_id={ds}",
                f"/api/analytics/overview?dataset_id={ds}"):
        assert client.get(url, headers=auth(b_tok)).status_code == 404, url
        assert client.get(url, headers=auth(a_tok)).status_code == 200, url
    tx = client.get(f"/api/transactions?dataset_id={ds}", headers=auth(a_tok)).json()["items"][0]["id"]
    assert client.get(f"/api/transactions/{tx}", headers=auth(b_tok)).status_code == 404
    assert client.post("/api/detection/run", headers=auth(b_tok), json={"dataset_id": ds}).status_code == 404
    assert client.get("/api/teams", headers=auth(b_tok)).json() == []
    assert client.delete(f"/api/teams/{team['id']}", headers=h).status_code == 409  # still owns a dataset


def test_four_eyes_closure(client, admin_token):
    h = auth(admin_token)
    rid, rtok = _user(client, admin_token, "rita", "reviewer")
    ds = _synthetic(client, admin_token)
    client.post("/api/detection/run", headers=h, json={"dataset_id": ds})
    high = client.get(f"/api/alerts?dataset_id={ds}&priority=high", headers=h).json()["items"][0]
    p = client.patch(f"/api/alerts/{high['id']}", headers=h, json={"status": "closed_false_positive"}).json()
    assert p["status"] != "closed_false_positive" and p["pending_status"] == "closed_false_positive"
    assert client.get("/api/alerts?pending_approval=true", headers=h).json()["total"] == 1
    assert client.post(f"/api/alerts/{high['id']}/closure", headers=h, json={"approve": True}).status_code == 403
    ok = client.post(f"/api/alerts/{high['id']}/closure", headers=auth(rtok), json={"approve": True, "note": "agreed"})
    assert ok.status_code == 200 and ok.json()["status"] == "closed_false_positive" and ok.json()["pending_status"] is None
    assert client.post(f"/api/alerts/{high['id']}/closure", headers=auth(rtok), json={"approve": True}).status_code == 409
    low = client.get(f"/api/alerts?dataset_id={ds}&priority=low", headers=h).json()["items"]
    if low:  # lower priorities close directly
        assert client.patch(f"/api/alerts/{low[0]['id']}", headers=h,
                            json={"status": "closed_no_concern"}).json()["status"] == "closed_no_concern"


def test_shared_rate_limit_counts_in_database():
    ratelimit.check("unit:1.2.3.4", 2, 60)
    ratelimit.check("unit:1.2.3.4", 2, 60)
    with pytest.raises(HTTPException) as e:
        ratelimit.check("unit:1.2.3.4", 2, 60)
    assert e.value.status_code == 429
    ratelimit.check("unit:other", 2, 60)  # separate key, separate count


def test_stale_runs_use_heartbeat(client, admin_token):
    ds, _, _ = _import(client, auth(admin_token), "hb", CSV + b"T1,A,B,2025-01-01T10:00:00Z,100\n")
    old = datetime.now(UTC) - timedelta(minutes=10)
    with SessionLocal() as db:
        dead = DetectionRun(dataset_id=ds, dataset_version=1, status="running", scope={}, rule_versions=[], scoring_version=1,
                            started_at=old, heartbeat_at=old)
        live = DetectionRun(dataset_id=ds, dataset_version=1, status="running", scope={}, rule_versions=[], scoring_version=1,
                            started_at=old, heartbeat_at=datetime.now(UTC))
        db.add_all([dead, live])
        db.commit()
        assert fail_stale_runs(db) == 1
        db.refresh(dead), db.refresh(live)
        assert dead.status == "failed" and live.status == "running"


def test_streaming_import_spans_chunks(client, admin_token, monkeypatch):
    from app.services.ingestion import files
    monkeypatch.setattr(files, "CHUNK_ROWS", 2)
    body = CSV + b"T1,A,B,2025-01-01T10:00:00Z,100\nT2,B,C,2025-01-01T11:00:00Z,90\n" \
                 b"T3,C,D,2025-01-01T12:00:00Z,80\nT1,A,B,2025-01-01T10:00:00Z,100\nT5,D,,2025-01-01T13:00:00Z,70\n"
    ds, v, c = _import(client, auth(admin_token), "chunks", body)
    assert v["total_rows"] == 5 and v["valid_rows"] == 3
    rows = {e["row"]: e["code"] for e in v["sample_errors"]}
    assert rows == {4: "duplicate_transaction", 5: "missing_account_reference"}  # row numbers survive chunking
    assert c["inserted"] == 3 and c["row_count"] == 3


def test_api_key_realtime_scoring(client, admin_token):
    h = auth(admin_token)
    ds = _synthetic(client, admin_token)
    sender = client.get(f"/api/transactions?dataset_id={ds}&page_size=1", headers=h).json()["items"][0]["from_account"]
    client.post("/api/watchlists", headers=h, json={"list_name": "sanctions", "identifier": "MULE-9", "reason": "t"})
    k = client.post("/api/api-keys", headers=h, json={"name": "core banking", "dataset_id": ds}).json()
    assert k["key"].startswith("tg_") and "key" not in client.get("/api/api-keys", headers=h).json()[0]
    hk = {"X-API-Key": k["key"]}
    body = {"transaction": {"from_account": sender, "to_account": "MULE-9", "amount": "950000", "currency": "INR"}}
    r = client.post("/api/v1/score", headers=hk, json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    codes = {i["indicator"] for i in out["indicators"]}
    assert {"watchlist_match", "new_receiver", "near_threshold"} <= codes
    assert out["risk_band"] in ("medium", "high") and out["recommendation"] == "review"
    assert client.post("/api/v1/score", json=body).status_code == 401
    assert client.post("/api/v1/score", headers=hk, json={**body, "dataset_id": ds + 999}).status_code == 403
    client.delete(f"/api/api-keys/{k['id']}", headers=h)
    assert client.post("/api/v1/score", headers=hk, json=body).status_code == 401


def test_entity_resolution_across_datasets(client, admin_token):
    h = auth(admin_token)
    d1, _, _ = _import(client, h, "bank A", CSV + b"T1,SHARED-1,B,2025-01-01T10:00:00Z,100\n")
    d2, _, _ = _import(client, h, "bank B", CSV + b"U1,SHARED-1,Q,2025-02-01T10:00:00Z,50\n")
    pk = client.get(f"/api/accounts/lookup?dataset_id={d1}&external_id=SHARED-1", headers=h).json()["id"]
    m = client.get(f"/api/accounts/{pk}/matches", headers=h).json()["matches"]
    assert len(m) == 1 and m[0]["dataset_id"] == d2 and m[0]["signals"] == ["same_account_id"] and m[0]["confidence"] == 0.9


def test_regulatory_filing_drafts(client, admin_token):
    h = auth(admin_token)
    ds = _synthetic(client, admin_token)
    client.post("/api/detection/run", headers=h, json={"dataset_id": ds})
    alert = client.get(f"/api/alerts?dataset_id={ds}", headers=h).json()["items"][0]
    inv = client.post("/api/investigations", headers=h, json={"title": "Mule ring", "alert_ids": [alert["id"]]}).json()
    client.patch(f"/api/investigations/{inv['id']}", headers=h,
                 json={"conclusion": "warrants_escalation", "conclusion_reasoning": "Funds layered within hours."})
    for fmt, regime, narrative_key in (("str", "FIU-IND", None), ("sar", "FinCEN", "part_V_narrative")):
        rep = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv["id"], "format": fmt})
        assert rep.status_code == 201, rep.text
        doc = client.get(f"/api/reports/{rep.json()['id']}", headers=h).json()
        assert doc["draft"] is True and regime in doc["regime"] and doc["fields_to_complete"] and not doc["warnings"]
        text = doc[narrative_key] if narrative_key else doc["suspicion"]["grounds_of_suspicion"]
        assert "Funds layered within hours." in text


def test_oidc_single_sign_on(client, admin_token, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric import rsa
    from app.api import sso
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="k1", use="sig", alg="RS256")
    iss = "https://idp.example.test"
    s = get_settings()
    for k, v in {"oidc_issuer": iss, "oidc_client_id": "traceguard", "oidc_client_secret": "shh",
                 "oidc_redirect_uri": "http://tg.example.test/api/auth/oidc/callback",
                 "oidc_allowed_domains": "corp.test"}.items():
        monkeypatch.setattr(s, k, v)
    sso._discovery.clear()
    meta = {"issuer": iss, "authorization_endpoint": iss + "/authorize", "token_endpoint": iss + "/token",
            "jwks_uri": iss + "/jwks"}
    monkeypatch.setattr(sso, "_fetch_json", lambda url: meta if url.endswith("openid-configuration") else {"keys": [jwk]})
    assert client.get("/api/auth/oidc/config").json()["enabled"] is True

    login = client.get("/api/auth/oidc/login", follow_redirects=False)
    assert login.status_code == 302
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(login.headers["location"]).query))
    assert q["code_challenge_method"] == "S256" and q["client_id"] == "traceguard"
    seen = {}

    def token_endpoint(url, data):
        seen.update(data)
        now = int(time.time())
        claims = {"iss": iss, "aud": "traceguard", "sub": "u-123", "iat": now, "exp": now + 300, "nonce": q["nonce"],
                  "email": "Dana@corp.test", "email_verified": True, "preferred_username": "dana"}
        return {"id_token": jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})}
    monkeypatch.setattr(sso, "_post_form", token_endpoint)

    cb = client.get(f"/api/auth/oidc/callback?code=abc&state={q['state']}", follow_redirects=False)
    assert cb.status_code == 302 and "#sso=" in cb.headers["location"], cb.headers["location"]
    verifier = seen["code_verifier"]
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode() == q["code_challenge"]
    tok = client.post("/api/auth/oidc/exchange", json={"token": cb.headers["location"].split("#sso=")[1]})
    assert tok.status_code == 200
    me = client.get("/api/auth/me", headers=auth(tok.json()["access_token"])).json()
    assert me["username"] == "dana" and me["role"] == "viewer"
    replay = client.post("/api/auth/oidc/exchange", json={"token": cb.headers["location"].split("#sso=")[1]})
    assert replay.status_code == 401  # hand-off token is single use

    bad_state = client.get("/api/auth/oidc/callback?code=abc&state=forged", follow_redirects=False)
    assert "#sso_error=" in bad_state.headers["location"]


def test_google_sign_in(client, monkeypatch):
    from app.api import sso
    from app.core.security import create_purpose_token, new_totp_secret, totp_now
    from app.models import User
    s = get_settings()
    for k, v in {"oidc_issuer": sso.GOOGLE_ISSUER, "oidc_client_id": "cid", "oidc_allowed_domains": "",
                 "oidc_redirect_uri": "http://tg.example.test/api/auth/oidc/callback"}.items():
        monkeypatch.setattr(s, k, v)
    cfg = client.get("/api/auth/oidc/config").json()
    assert cfg["enabled"] and cfg["google"] and cfg["signup"] and cfg["approval"] and cfg["role"] == "viewer"

    def claims(sub, email, verified=True):
        return {"iss": sso.GOOGLE_ISSUER, "sub": sub, "email": email, "email_verified": verified}

    with SessionLocal() as db:
        with pytest.raises(PermissionError):  # must not take the first (admin) account
            sso.resolve_user(db, claims("g0", "early@gmail.com"))
    admin = client.post("/api/auth/register", json={
        "username": "boss", "password": "correct-horse-1", "email": "boss@gmail.com"}).json()
    assert admin["role"] == "admin"

    with SessionLocal() as db:
        # an unverified address must not take over the account that owns it
        with pytest.raises(PermissionError, match="approval"):
            sso.resolve_user(db, claims("g9", "boss@gmail.com", verified=False))
        linked = sso.resolve_user(db, claims("g1", "Boss@gmail.com"))
        assert linked.id == admin["id"] and linked.role.name == "admin"
        for _ in range(2):  # a new account waits for an admin, and retrying does not create another
            with pytest.raises(PermissionError, match="approval"):
                sso.resolve_user(db, claims("g2", "new@gmail.com"))
        new = db.query(User).filter(User.email == "new@gmail.com").one()
        assert new.role.name == "viewer" and not new.is_active
        h = auth(client.post("/api/auth/login", json={"username": "boss", "password": "correct-horse-1"}).json()["access_token"])
        assert {u["username"] for u in client.get("/api/users", headers=h).json() if u["pending"]} >= {"new"}
        assert client.patch(f"/api/users/{new.id}", json={"is_active": True}, headers=h).status_code == 200
        db.expire_all()
        assert sso.resolve_user(db, claims("g2", "new@gmail.com")).id == new.id  # returning user
        monkeypatch.setattr(s, "oidc_allowed_domains", "corp.test")  # a domain list replaces approval
        assert sso.resolve_user(db, claims("g3", "dana@corp.test")).is_active
        secret = new_totp_secret()
        db.get(User, linked.id).totp_secret = secret
        db.commit()

    tok = create_purpose_token({"sub": str(admin["id"]), "jti": "google-mfa"}, "sso", 2)
    r = client.post("/api/auth/oidc/exchange", json={"token": tok}).json()
    assert r["mfa_required"] and not r["access_token"]
    done = client.post("/api/auth/login/mfa", json={"mfa_token": r["mfa_token"], "code": totp_now(secret)})
    assert done.status_code == 200 and done.json()["access_token"]
