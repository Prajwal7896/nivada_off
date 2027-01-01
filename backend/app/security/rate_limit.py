"""HTTP rate limiting using an in-process SlowAPI storage backend.

NOTE: Counters are stored in-memory per process (`memory://`). This preserves
rate limiting without any external broker for single-process deployments,
development, and tests. In multi-worker or multi-instance production
deployments, enforce shared limits at the reverse proxy/API gateway layer.
"""

import ipaddress
import os

from dotenv import load_dotenv
from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

load_dotenv()

APP_ENV = os.getenv("APP_ENV", "development").strip().lower()


def get_client_ip(request: Request) -> str:
    if APP_ENV == "production":
        forwarded_ip = request.headers.get("cf-connecting-ip")

        if forwarded_ip:
            try:
                return str(ipaddress.ip_address(forwarded_ip.strip()))
            except ValueError:
                pass

    return get_remote_address(request)


limiter = Limiter(
    key_func=get_client_ip,
    storage_uri="memory://",
    default_limits=[],
)
