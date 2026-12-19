from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import AuditEvent, User
from tests.conftest import auth


def test_health_reports_database(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"


def test_first_user_becomes_admin_and_bootstrap_closes(client):
    assert client.get("/api/auth/bootstrap-status").json() == {"needs_setup": True, "signup": True}
    r = client.post("/api/auth/register", json={"username": "first", "password": "long-enough-pw"})
    assert r.status_code == 201
    assert r.json()["role"] == "admin"
    assert client.get("/api/auth/bootstrap-status").json() == {"needs_setup": False, "signup": True}


def test_anonymous_cannot_register_after_bootstrap(client, admin_token):
    r = client.post("/api/auth/register", json={"username": "intruder", "password": "long-enough-pw"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "http_403"


def test_signup_waits_for_admin(client, admin_token, monkeypatch):
    h = auth(admin_token)
    new = {"username": "new.person", "password": "long-enough-pw"}

    def login(password=new["password"]):
        return client.post("/api/auth/login", json={"username": "new.person", "password": password})

    assert client.post("/api/auth/signup", json={**new, "role": "admin"}).status_code == 202
    assert client.post("/api/auth/signup", json={**new, "username": "New.Person"}).status_code == 409
    assert login().status_code == 403 and "approval" in login().json()["error"]["message"]
    assert login("wrong-password").status_code == 401  # a stranger cannot tell the request exists
    row = next(u for u in client.get("/api/users", headers=h).json() if u["username"] == "new.person")
    assert row["pending"] and not row["is_active"] and row["role"] == "viewer"

    assert client.delete(f"/api/users/{row['id']}").status_code == 401
    assert client.delete(f"/api/users/{row['id']}", headers=h).status_code == 204
    assert login().status_code == 401

    assert client.post("/api/auth/signup", json=new).status_code == 202
    uid = next(u["id"] for u in client.get("/api/users", headers=h).json() if u["username"] == "new.person")
    assert client.patch(f"/api/users/{uid}", json={"is_active": True}, headers=h).status_code == 200
    assert login().json()["user"]["role"] == "viewer"
    assert client.delete(f"/api/users/{uid}", headers=h).status_code == 409  # approved accounts keep their history

    monkeypatch.setattr(get_settings(), "signup_enabled", False)
    assert client.post("/api/auth/signup", json={**new, "username": "other"}).status_code == 403


def test_admin_and_user_sign_in_are_separate(client, admin_token):
    client.post("/api/auth/register", headers=auth(admin_token),
                json={"username": "ana", "password": "long-enough-pw", "role": "investigator"})

    def login(username, password, login_as):
        return client.post("/api/auth/login", json={"username": username, "password": password, "login_as": login_as})

    assert login("admin", "correct-horse-1", "admin").json()["user"]["role"] == "admin"
    assert login("ana", "long-enough-pw", "user").json()["user"]["role"] == "investigator"
    for name, pw, form in (("ana", "long-enough-pw", "admin"), ("admin", "correct-horse-1", "user")):
        r = login(name, pw, form)
        assert r.status_code == 403 and "access_token" not in r.json()
    assert login("admin", "wrong-password", "user").status_code == 401  # never reveals who is an admin
    assert login("ana", "long-enough-pw", "owner").status_code == 422


def test_signup_cannot_take_the_admin_account(client):
    r = client.post("/api/auth/signup", json={"username": "early", "password": "long-enough-pw"})
    assert r.status_code == 409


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
