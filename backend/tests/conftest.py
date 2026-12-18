"""Test setup. Uses a throwaway SQLite file by default; set TEST_DATABASE_URL to an empty
PostgreSQL database to run the same suite against Postgres."""
import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="traceguard-test-")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
os.environ["DATA_DIR"] = _tmp

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]


def _alembic_cfg() -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    return cfg


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    command.upgrade(_alembic_cfg(), "head")
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_tables(migrated_db):
    yield
    from app.core import ratelimit
    from app.services.graph_engine import cache
    cache.clear()  # raw deletes below bypass delete_dataset(), which normally invalidates
    ratelimit.reset()
    # Wipe data between tests but keep the seeded roles.
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            if table.name != "roles":
                conn.execute(table.delete())


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def admin_token(client) -> str:
    client.post("/api/auth/register", json={"username": "admin", "password": "correct-horse-1"})
    r = client.post("/api/auth/login", json={"username": "admin", "password": "correct-horse-1"})
    return r.json()["access_token"]


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
