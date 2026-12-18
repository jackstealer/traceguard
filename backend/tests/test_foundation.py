from sqlalchemy import select

from app.core.db import SessionLocal
from app.models import AuditEvent, User
from tests.conftest import auth


def test_health_reports_database(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"


def test_first_user_becomes_admin_and_bootstrap_closes(client):
    assert client.get("/api/auth/bootstrap-status").json() == {"needs_setup": True}
    r = client.post("/api/auth/register", json={"username": "first", "password": "long-enough-pw"})
    assert r.status_code == 201
    assert r.json()["role"] == "admin"
    assert client.get("/api/auth/bootstrap-status").json() == {"needs_setup": False}


def test_anonymous_cannot_register_after_bootstrap(client, admin_token):
    r = client.post("/api/auth/register", json={"username": "intruder", "password": "long-enough-pw"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "http_403"


def test_admin_creates_user_with_role(client, admin_token):
    r = client.post("/api/auth/register", headers=auth(admin_token),
                    json={"username": "ana", "password": "long-enough-pw", "role": "investigator"})
    assert r.status_code == 201 and r.json()["role"] == "investigator"


def test_login_me_and_bad_password(client, admin_token):
    me = client.get("/api/auth/me", headers=auth(admin_token))
    assert me.status_code == 200 and me.json()["username"] == "admin"
    bad = client.post("/api/auth/login", json={"username": "admin", "password": "wrong-password"})
    assert bad.status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers=auth("garbage")).status_code == 401


def test_password_is_hashed_and_audit_written(client, admin_token):
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action)))
        stored = db.scalar(select(User.password_hash).where(User.username == "admin"))
    assert {"user.created", "user.login"} <= actions
    assert stored.startswith("$2") and "correct-horse-1" not in stored


def test_validation_error_shape(client):
    r = client.post("/api/auth/register", json={"username": "x", "password": "short"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"
