from fastapi import HTTPException, status
from sqlalchemy.orm import Session


def get_or_404(db: Session, model, pk: int, label: str | None = None):
    obj = db.get(model, pk)
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{label or model.__name__} {pk} not found")
    return obj


def page_params(page: int, page_size: int) -> tuple[int, int]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 500)
    return (page - 1) * page_size, page_size


def iso(dt) -> str | None:
    return dt.isoformat() if dt else None
