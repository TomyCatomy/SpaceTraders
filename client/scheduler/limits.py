"""Queued requests, statistics, and the rate-limit headers of a response."""
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Awaitable, Callable

import httpx


@dataclass(order=True)
class _Pending:
    priority: int
    seq: int
    send: Callable[[], Awaitable[httpx.Response]] = field(compare=False)
    future: asyncio.Future = field(compare=False)
    description: str = field(compare=False)
    queued_at: datetime = field(compare=False)
    attempts: int = field(default=0, compare=False)
    sent_at: datetime | None = field(default=None, compare=False)
    send_seq: int = field(default=0, compare=False)  # dispatch order of the latest attempt
    source: str | None = field(default=None, compare=False)  # request_source at submit
    asked_priority: int | None = field(default=None, compare=False)  # `priority` before a 429 retry changed it
    waiting_since: datetime | None = field(default=None, compare=False)  # queued (or requeued after a 429) at


@dataclass
class SchedulerStats:
    queued: int
    queued_by_priority: dict[int, int]
    in_flight: int
    sent: int
    rate_limited: int
    oldest_wait_seconds: float
    paused_until: datetime | None
    pool_tokens: float
    synced: bool = False  # a response with rate-limit headers has been seen
    clock_offset_seconds: float = 0.0  # estimated server rate-limiter clock minus ours


@dataclass
class RateLimitInfo:
    """What one response says about the server's rate limiter; see `parse_rate_limit`."""
    limit_per_second: int
    remaining: int
    reset: datetime  # end of the server's current one-second window, server clock
    retry_after: float | None = None  # 429 only: exact seconds left in the window, from the error body


def parse_rate_limit(response: httpx.Response) -> RateLimitInfo | None:
    """
    Read the `X-RateLimit-*` headers and, on 429, the error body's `data`. None if they are missing or malformed.

    Measured live (docs/architecture.md): `remaining` is what is left of the per-second allowance in a fixed
    one-second window that starts with the first request after the previous window ended, and `reset` is that
    window's end. The burst pool is not reported: requests drawn from it show `remaining: 0`. On 2xx `Retry-After` is
    always `1` and means nothing; on 429 the body's `retryAfter` is the exact, fractional time left in the window.
    """
    info = _from_headers(response.headers)
    if response.status_code == 429:
        info = _with_429_body(info, response)
    return info


def _from_headers(headers: httpx.Headers) -> RateLimitInfo | None:
    try:
        return RateLimitInfo(int(headers["x-ratelimit-limit-per-second"]), int(headers["x-ratelimit-remaining"]),
                             _parse_iso(headers["x-ratelimit-reset"]))
    except (KeyError, ValueError):
        return None


def _with_429_body(info: RateLimitInfo | None, response: httpx.Response) -> RateLimitInfo | None:
    """A 429's error body: the exact `retryAfter`, and the limits if the headers lacked them."""
    try:
        data = response.json()["error"]["data"]
        if info is None:
            info = RateLimitInfo(int(data["limitPerSecond"]), int(data["remaining"]), _parse_iso(data["reset"]))
        info.retry_after = max(0.0, float(data["retryAfter"]))
    except (KeyError, ValueError, TypeError):
        pass
    return info


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp without a time zone")
    return parsed


_WINDOW = timedelta(seconds=1)  # the server's per-second window


_MAX_OFFSET = 5.0  # clock offset samples beyond this many seconds are ignored as nonsense


def _retry_after_seconds(response: httpx.Response) -> float:
    try:
        return max(0.0, float(response.headers.get("retry-after", "1")))
    except ValueError:
        return 1.0
