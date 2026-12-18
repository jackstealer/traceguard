"""In-process cache of built graphs, keyed by (dataset_id, dataset_version).
shortcut: per-process memory cache; with several uvicorn workers each builds its own copy.
Move to a shared store only if multi-worker deployments need it."""
import threading

_cache: dict[int, tuple[int, object]] = {}
_lock = threading.Lock()


def get(dataset_id: int, version: int):
    with _lock:
        hit = _cache.get(dataset_id)
    return hit[1] if hit and hit[0] == version else None


def put(dataset_id: int, version: int, value) -> None:
    with _lock:
        _cache[dataset_id] = (version, value)


def clear() -> None:
    with _lock:
        _cache.clear()


def invalidate(dataset_id: int) -> None:
    with _lock:
        _cache.pop(dataset_id, None)
