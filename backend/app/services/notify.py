"""Optional outbound notifications (NOTIFY_WEBHOOK_URL). Best effort: a failing webhook never
breaks detection or triage. Payloads carry IDs and counts only, never transaction details."""
import logging
import threading

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings

log = logging.getLogger("traceguard.notify")


def _post(payload: dict) -> None:
    url = get_settings().notify_webhook_url
    if not url:
        return

    def send():
        try:
            httpx.post(url, json=payload, timeout=10).raise_for_status()
        except httpx.HTTPError as e:
            log.warning("notification webhook failed: %s", type(e).__name__)
    threading.Thread(target=send, daemon=True).start()


def new_alerts(db: Session, run) -> None:
    from app.models import Alert
    if not get_settings().notify_webhook_url:
        return
    high = db.scalars(select(Alert.id).where(Alert.detection_run_id == run.id, Alert.priority == "high")).all()
    watch = db.scalars(select(Alert.id).where(Alert.detection_run_id == run.id, Alert.category == "watchlist")).all()
    if high or watch:
        _post({"event": "detection.completed", "detection_run_id": run.id, "dataset_id": run.dataset_id,
               "alerts": (run.stats or {}).get("alerts", 0), "high_priority_alert_ids": high[:100],
               "watchlist_alert_ids": watch[:100],
               "text": f"TraceGuard run {run.id}: {len(high)} high-priority alert(s), {len(watch)} watchlist match(es)."})


def assigned(alert_id: int, assignee: str, by: str) -> None:
    _post({"event": "alert.assigned", "alert_id": alert_id, "assignee": assignee, "by": by,
           "text": f"TraceGuard alert {alert_id} assigned to {assignee} by {by}."})
