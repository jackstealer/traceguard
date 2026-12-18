from sqlalchemy.orm import Session

from app.models import AuditEvent, User


def record(db: Session, user: User | None, action: str, entity_type: str,
           entity_id: object = None, **details) -> AuditEvent:
    """Add an audit event to the current transaction; the caller commits."""
    event = AuditEvent(
        user_id=user.id if user else None,
        action=action,
        entity_type=entity_type,
        entity_id=None if entity_id is None else str(entity_id),
        details=details,
    )
    db.add(event)
    return event
