"""Small in-memory sliding-window rate limiter.

State lives in this process, so limits apply per worker. Put a shared store
(Redis) or an API gateway in front when running several workers.
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.config import get_settings
from app.security import authenticated_owner, is_workspace_owner


class SlidingWindowRateLimiter:
    def __init__(self, max_keys: int = 10_000) -> None:
        self._events: dict[str, tuple[float, deque[float]]] = {}
        self._max_keys = max(1, max_keys)

    def check(
        self,
        key: str,
        limit: int,
        window_seconds: float,
        *,
        now: float | None = None,
    ) -> float:
        """Record a hit. Return 0.0 when allowed, else seconds until a retry may succeed."""

        if limit <= 0:
            return 0.0
        now = time.monotonic() if now is None else now

        entry = self._events.get(key)
        if entry is None:
            events: deque[float] = deque()
            self._events[key] = (window_seconds, events)
        else:
            events = entry[1]
        cutoff = now - window_seconds
        while events and events[0] <= cutoff:
            events.popleft()

        if len(events) >= limit:
            return max(events[0] + window_seconds - now, 0.001)

        events.append(now)
        if len(self._events) > self._max_keys:
            self._evict(now)
        return 0.0

    def _evict(self, now: float) -> None:
        stale = [
            key
            for key, (window, events) in self._events.items()
            if not events or events[-1] <= now - window
        ]
        for key in stale:
            del self._events[key]

        # Hard memory cap under high-cardinality bursts: drop oldest entries.
        overflow = len(self._events) - self._max_keys
        if overflow > 0:
            for oldest_key in list(self._events.keys())[:overflow]:
                self._events.pop(oldest_key, None)

    def reset(self) -> None:
        self._events.clear()


_limiter = SlidingWindowRateLimiter()


def reset_rate_limits() -> None:
    """Forget all recorded hits (used by tests)."""

    _limiter.reset()


def _client_ip(request: Request, *, trust_proxy_headers: bool) -> str:
    if trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            first = forwarded.split(",", 1)[0].strip()
            if first:
                return first
    return request.client.host if request.client else "unknown"


def _identity(
    request: Request,
    owner_id: str | None,
    *,
    trust_proxy_headers: bool = False,
) -> str:
    # Anonymous workspace IDs are client-supplied, so bucket them by client IP
    # rather than letting a caller bypass rate limits by rotating X-Workspace-ID.
    if owner_id and not is_workspace_owner(owner_id):
        return f"owner:{owner_id}"
    return f"ip:{_client_ip(request, trust_proxy_headers=trust_proxy_headers)}"


def _too_many(retry_after: float, what: str) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=f"Rate limit exceeded for {what}. Retry later.",
        headers={"Retry-After": str(math.ceil(retry_after))},
    )


async def limit_requests(
    request: Request,
    owner_id: Annotated[str | None, Depends(authenticated_owner)] = None,
) -> None:
    """General per-client request limit."""

    settings = get_settings()
    retry = _limiter.check(
        f"general:{_identity(request, owner_id, trust_proxy_headers=settings.trust_proxy_headers)}",
        settings.rate_limit_per_minute,
        60.0,
    )
    if retry:
        raise _too_many(retry, "requests")


async def limit_analysis(
    request: Request,
    owner_id: Annotated[str | None, Depends(authenticated_owner)] = None,
) -> None:
    """Stricter limit for endpoints that spend LLM quota."""

    settings = get_settings()
    retry = _limiter.check(
        f"analysis:{_identity(request, owner_id, trust_proxy_headers=settings.trust_proxy_headers)}",
        settings.analysis_rate_limit_per_hour,
        3600.0,
    )
    if retry:
        raise _too_many(retry, "analysis runs")
