"""Lightweight in-memory sliding-window rate limiter for API endpoints."""

from __future__ import annotations

from collections import deque
import math
import time

from fastapi import Request, status

from app.core.exceptions import AppError


class SlidingWindowRateLimiter:
    """Tracks request timestamps per key in a rolling time window."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        code: str = "RATE_LIMITED",
        detail: str = "Too many requests. Please try again later.",
        max_keys: int = 10000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.code = code
        self.detail = detail
        self._max_keys = max_keys
        self._buckets: dict[str, deque[float]] = {}
        self._ops_since_prune = 0

    def _prune_stale_keys(self, cutoff: float) -> None:
        stale_keys = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
        for k in stale_keys:
            del self._buckets[k]
        # Hard cap memory if flooded by unique keys.
        if len(self._buckets) > self._max_keys:
            excess = len(self._buckets) - self._max_keys
            for k in list(self._buckets.keys())[:excess]:
                del self._buckets[k]

    def check_and_record(self, key: str) -> None:
        """Record a request for ``key`` or raise HTTP 429 with ``Retry-After``."""
        now = time.monotonic()
        cutoff = now - self.window_seconds

        self._ops_since_prune += 1
        if self._ops_since_prune >= 256:
            self._ops_since_prune = 0
            self._prune_stale_keys(cutoff)

        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = deque()
            self._buckets[key] = bucket

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            retry_after = max(0.1, round(self.window_seconds - (now - bucket[0]), 2))
            retry_header = str(max(1, math.ceil(retry_after)))
            raise AppError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=self.detail,
                code=self.code,
                extra={"retry_after_seconds": retry_after},
                headers={"Retry-After": retry_header},
            )

        bucket.append(now)


def get_client_ip(request: Request, *, trust_proxy_headers: bool = False) -> str:
    """Resolve client IP safely (only trusts ``X-Forwarded-For`` when configured)."""
    if trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            first_ip = forwarded.split(",")[0].strip()
            if first_ip:
                return first_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"
