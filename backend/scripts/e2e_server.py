"""Start an isolated backend for browser E2E tests: fresh SQLite DB, migrations, uvicorn.
Usage: python scripts/e2e_server.py [port]"""
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8001
tmp = tempfile.mkdtemp(prefix="traceguard-e2e-")
os.environ.update(DATABASE_URL=f"sqlite:///{tmp}/e2e.db", JWT_SECRET="e2e-only-secret-" + "x" * 32, DATA_DIR=tmp,
                  CORS_ORIGINS='["http://localhost:5174"]', LLM_API_KEY="", LLM_MODEL="")
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")

import uvicorn  # noqa: E402

uvicorn.run("app.main:app", host="127.0.0.1", port=port, log_level="warning")
