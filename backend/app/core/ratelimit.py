"""Fixed-window rate limiter stored in the database, so every API worker and host shares one count.

Each (key, window) pair is one row, incremented atomically with INSERT ... ON CONFLICT DO UPDATE.
shortcut: a fixed window allows up to twice the limit across a window boundary; switch to a sliding
window (or Redis) only if that burst matters."""
import random
import time

from fastapi import HTTPException, Request
from sqlalchemy import delete

from app.core.db import engine
from app.models.identity import RateLimitCounter


def _insert():
    if engine.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


def check(key: str, limit: int, window_seconds: float) -> None:
    window = int(window_seconds)
    start = int(time.time()) // window * window
    stmt = _insert()(RateLimitCounter).values(key=key[:200], window_start=start, count=1)
    stmt = stmt.on_conflict_do_update(index_elements=["key", "window_start"],
                                      set_={"count": RateLimitCounter.count + 1}).returning(RateLimitCounter.count)
    with engine.begin() as conn:
        count = conn.execute(stmt).scalar_one()
        if random.random() < 0.01:  # occasional cleanup of expired windows
            conn.execute(delete(RateLimitCounter).where(RateLimitCounter.window_start > 0,
                                                        RateLimitCounter.window_start < start - 3600))
            conn.execute(delete(RateLimitCounter).where(RateLimitCounter.window_start == 0,
                                                        RateLimitCounter.count < int(time.time()) - 86400))
    if count > limit:
        retry = max(1, start + window - int(time.time()))
        raise HTTPException(429, "Too many requests; please wait and try again", headers={"Retry-After": str(retry)})


def first_use(key: str) -> bool:
    """True the first time a key is seen (remembered for a day): replay protection for one-time tokens.
    Stored with window_start=0 so the key alone is unique; count holds the time it was first seen."""
    from sqlalchemy.exc import IntegrityError
    try:
        with engine.begin() as conn:
            conn.execute(RateLimitCounter.__table__.insert().values(key=key[:200], window_start=0, count=int(time.time())))
        return True
    except IntegrityError:
        return False


def limiter(name: str, limit: int, window_seconds: float):
    def dep(request: Request) -> None:
        check(f"{name}:{request.client.host if request.client else 'unknown'}", limit, window_seconds)
    return dep


def reset() -> None:
    with engine.begin() as conn:
        conn.execute(delete(RateLimitCounter))
