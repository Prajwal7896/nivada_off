"""Direct PostgreSQL pass-through helpers (no external cache dependency)."""

from functools import wraps


def cache_complaint_response(namespace: str):
    """Preserve route decorator contract while reading directly from PostgreSQL."""
    del namespace

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            return func(*args, **kwargs)

        return wrapper

    return decorator


def invalidate_complaint_cache() -> None:
    """No-op: complaint queries read authoritative state directly from PostgreSQL."""


async def invalidate_complaint_cache_async() -> None:
    """No-op: complaint queries read authoritative state directly from PostgreSQL."""
