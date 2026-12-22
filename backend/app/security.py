import hmac
import re
import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Request


def sanitize_filename(name: str) -> str:
    name = (name or "file").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^\w.\- ]", "_", name, flags=re.UNICODE).strip(" .")
    return (name or "file")[:200]


def make_auth(settings):
    def auth(request: Request, x_api_key: str | None = Header(default=None)):
        if not settings.auth_required:
            return "anonymous"
        key = x_api_key or request.query_params.get("api_key") or ""
        for k in settings.api_keys:
            if hmac.compare_digest(k, key):
                return k[:4] + "…"
        raise HTTPException(401, "Missing or invalid API key")
    return auth


class RateLimiter:
    """Sliding-window limiter per client. In-process; use Redis/gateway limits behind multiple replicas."""

    def __init__(self, per_minute):
        self.per_minute, self.hits = per_minute, defaultdict(deque)

    def check(self, client: str, cost: int = 1):
        if self.per_minute <= 0:
            return
        now, q = time.monotonic(), self.hits[client]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) + cost > self.per_minute:
            raise HTTPException(429, "Rate limit exceeded. Slow down and retry shortly.")
        q.extend([now] * cost)
