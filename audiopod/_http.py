"""
Retry and polling rules shared by the clients and services (PLAT-4805).
"""

import asyncio
import random
from typing import Any

import aiohttp
import requests

from .exceptions import APIError

CONNECT_TIMEOUT = 10
RETRY_STATUSES = (502, 503, 504)
RETRY_DELAYS = (1, 3)

#: POST routes whose server dedupes on ``Idempotency-Key``. Every POST carries a
#: key, but only these are retried after a timeout or 502/503/504: on a route
#: that ignores the key a retry could start (and charge for) a second job. Add a
#: prefix here as the backend rolls the header out route by route.
IDEMPOTENT_POST_PREFIXES = ("/api/v1/music/",)


def retry_count(method: str, endpoint: str, max_retries: int) -> int:
    """How many times a failed request may be retried."""
    method = method.upper()
    safe = method == "GET" or (
        method == "POST" and endpoint.startswith(IDEMPOTENT_POST_PREFIXES)
    )
    return min(max_retries, len(RETRY_DELAYS)) if safe else 0


def retry_delay(attempt: int) -> float:
    """Back-off before retry number ``attempt`` (1-based), with jitter."""
    return RETRY_DELAYS[attempt - 1] + random.uniform(0, 0.5)


def rewind_files(files: Any) -> None:
    """Seek upload handles back to the start so a retry resends the whole file."""
    for spec in (files or {}).values():
        handle = spec[1] if isinstance(spec, (tuple, list)) else spec
        if hasattr(handle, "seek"):
            handle.seek(0)


def is_transient(exc: BaseException) -> bool:
    """A network failure or 502/503/504: worth polling again, not a job failure."""
    if isinstance(exc, APIError):
        return exc.status_code in RETRY_STATUSES
    return isinstance(
        exc,
        (requests.ConnectionError, requests.Timeout, aiohttp.ClientConnectionError, asyncio.TimeoutError),
    )


def poll_delay(job: Any, default: float) -> float:
    """The server's ``poll_after_seconds`` hint when present, else ``default``."""
    after = job.get("poll_after_seconds") if isinstance(job, dict) else None
    if isinstance(after, (int, float)) and not isinstance(after, bool) and after > 0:
        return after
    return default
