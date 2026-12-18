import hmac
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import __version__
from app.core.config import get_settings
from app.core.db import get_db

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health(db: Session = Depends(get_db)) -> JSONResponse:
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # report, don't crash: this endpoint exists to describe failures
        db_ok = False
    body = {"status": "ok" if db_ok else "degraded", "version": __version__,
            "database": "ok" if db_ok else "unreachable"}
    return JSONResponse(body, status_code=200 if db_ok else 503)


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request, db: Session = Depends(get_db)) -> PlainTextResponse:
    """Prometheus text format. Protected by METRICS_TOKEN; disabled when it is unset."""
    token = get_settings().metrics_token
    if not token or not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {token}"):
        raise HTTPException(404, "Not found")
    from app.main import _metrics
    from app.models import Alert, DetectionRun, User
    now = datetime.now(UTC)
    open_alerts = db.scalar(select(func.count(Alert.id)).where(~Alert.status.like("closed%")))
    overdue = db.scalar(select(func.count(Alert.id)).where(~Alert.status.like("closed%"), Alert.due_at < now))
    running = db.scalar(select(func.count(DetectionRun.id)).where(DetectionRun.status.in_(("queued", "running"))))
    failed = db.scalar(select(func.count(DetectionRun.id)).where(DetectionRun.status == "failed"))
    users = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True)))
    lines = [
        ("traceguard_http_requests_total", "counter", _metrics["requests"]),
        ("traceguard_http_errors_5xx_total", "counter", _metrics["errors_5xx"]),
        ("traceguard_uptime_seconds", "gauge", round(time.time() - _metrics["started"])),
        ("traceguard_alerts_open", "gauge", open_alerts),
        ("traceguard_alerts_overdue", "gauge", overdue),
        ("traceguard_detection_runs_active", "gauge", running),
        ("traceguard_detection_runs_failed_total", "counter", failed),
        ("traceguard_users_active", "gauge", users),
    ]
    body = "".join(f"# TYPE {n} {t}\n{n} {v}\n" for n, t, v in lines)
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4")
