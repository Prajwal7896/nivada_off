from pathlib import Path

root = Path("backend/app")

cache_code = '''import json
import logging
from functools import wraps

import anyio
from redis.exceptions import RedisError

from backend.app.db import redis_client as redis_store
from backend.app.db.model import User

logger = logging.getLogger(__name__)

VERSION_KEY = "cache:complaints:version"
CACHE_TTL = 60


async def _set_cache(redis, key, value):
    await redis.set(key, value, ex=CACHE_TTL)


def cache_complaint_response(namespace):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            request = kwargs.get("request")
            db = kwargs.get("db")
            if request is None or db is None:
                return func(*args, **kwargs)

            user_id = request.session.get("user_id")
            if not user_id or not db.query(User.id).filter(User.id == user_id).first():
                return func(*args, **kwargs)

            redis = redis_store.redis_client
            if redis is None:
                return func(*args, **kwargs)

            try:
                version = anyio.from_thread.run(redis.get, VERSION_KEY) or "0"
                filters = sorted(request.query_params.multi_items())
                key_data = json.dumps(
                    [namespace, str(user_id), filters],
                    separators=(",", ":"),
                )
                import hashlib
                digest = hashlib.sha256(key_data.encode()).hexdigest()
                cache_key = f"cache:complaints:{version}:{namespace}:{digest}"

                cached = anyio.from_thread.run(redis.get, cache_key)
                if cached is not None:
                    return json.loads(cached)

                result = func(*args, **kwargs)
                anyio.from_thread.run(
                    _set_cache, redis, cache_key,
                    json.dumps(result, default=str),
                )
                return result

            except Exception:
                logger.exception("Dashboard cache failed; using database")
                return func(*args, **kwargs)

        return wrapper
    return decorator


def invalidate_complaint_cache():
    redis = redis_store.redis_client
    if redis is None:
        return
    try:
        anyio.from_thread.run(redis.incr, VERSION_KEY)
    except Exception:
        logger.exception("Complaint cache invalidation failed")


async def invalidate_complaint_cache_async():
    redis = redis_store.redis_client
    if redis is None:
        return
    try:
        await redis.incr(VERSION_KEY)
    except Exception:
        logger.exception("Complaint cache invalidation failed")
'''

(root / "db" / "cache.py").write_text(cache_code, encoding="utf-8")

def add_import(path, import_line):
    p = Path(path)
    s = p.read_text(encoding="utf-8")
    if import_line not in s:
        marker = "router = APIRouter"
        if marker not in s:
            raise RuntimeError(f"Router marker missing: {path}")
        s = s.replace(marker, import_line + "\n\n" + marker, 1)
    p.write_text(s, encoding="utf-8")

def decorate(path, function_name, namespace):
    p = Path(path)
    s = p.read_text(encoding="utf-8")
    marker = f"def {function_name}("
    replacement = f'@cache_complaint_response("{namespace}")\n{marker}'
    if replacement in s:
        return
    if s.count(marker) != 1:
        raise RuntimeError(f"Expected one {marker} in {path}; found {s.count(marker)}")
    s = s.replace(marker, replacement, 1)
    p.write_text(s, encoding="utf-8")

add_import(
    "backend/app/dashboard/user/insights.py",
    "from backend.app.db.cache import cache_complaint_response",
)
add_import(
    "backend/app/dashboard/user/map.py",
    "from backend.app.db.cache import cache_complaint_response",
)

decorate("backend/app/dashboard/user/insights.py", "get_insights", "user_insights")
decorate("backend/app/dashboard/user/insights.py", "get_map_data", "user_insights_map")
decorate("backend/app/dashboard/user/map.py", "get_map_data", "user_map")
decorate("backend/app/dashboard/user/map.py", "get_insights", "user_map_summary")

# Complaint creation: invalidate after both successful database commits.
p = Path("backend/app/complaint/complaints.py")
s = p.read_text(encoding="utf-8")
import_line = "from backend.app.db.cache import invalidate_complaint_cache_async"
if import_line not in s:
    marker = "router = APIRouter"
    if marker not in s:
        raise RuntimeError("Complaint router marker missing")
    s = s.replace(marker, import_line + "\n\n" + marker, 1)

target = "    db.add(prediction_log)\n    db.commit()\n\n    return {"
replacement = "    db.add(prediction_log)\n    db.commit()\n    await invalidate_complaint_cache_async()\n\n    return {"
if replacement not in s:
    if target not in s:
        raise RuntimeError("Complaint creation commit block not found")
    s = s.replace(target, replacement, 1)
p.write_text(s, encoding="utf-8")

# Officer status update: invalidate after successful commit.
p = Path("backend/app/dashboard/officer/officer_dashboard.py")
s = p.read_text(encoding="utf-8")
import_line = "from backend.app.db.cache import invalidate_complaint_cache"
if import_line not in s:
    marker = "router = APIRouter"
    if marker not in s:
        raise RuntimeError("Officer router marker missing")
    s = s.replace(marker, import_line + "\n\n" + marker, 1)

target = "    db.add(history)\n    db.commit()\n    db.refresh(complaint)"
replacement = "    db.add(history)\n    db.commit()\n    invalidate_complaint_cache()\n    db.refresh(complaint)"
if replacement not in s:
    if target not in s:
        raise RuntimeError("Officer status commit block not found")
    s = s.replace(target, replacement, 1)
p.write_text(s, encoding="utf-8")

print("Redis dashboard cache implementation applied.")
