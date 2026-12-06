"""
Process-wide API request scheduler.

SpaceTraders rate limits per IP address (`X-RateLimit-Type: IP Address`), so every agent and actor in a process must
share one scheduler. Callers submit a request and await its response; a single dispatcher task sends the
highest-priority waiting request each time a rate-limit token is free. The choice is made when a slot opens, not when
the request is queued, so urgent work can overtake queued background work and cancelled callers cost nothing.
"""
import asyncio
import heapq
import itertools
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import IntEnum
from typing import Awaitable, Callable, Protocol

import httpx

from runtime.clock import Clock, RealClock, sleep_until


class Priority(IntEnum):
    """Lower runs sooner."""
    CRITICAL = 0
    INCOME = 10
    MOVEMENT = 20
    BACKGROUND = 30


_RETRY_PRIORITY = -1  # rate-limited requests go back to the very front


class RequestListener(Protocol):
    """Told when the current task starts and stops waiting on the API (used for status display)."""

    def on_queued(self, description: str) -> None: ...

    def on_finished(self) -> None: ...


# Set once per actor task; every request made from that task inherits them.
request_priority: ContextVar[int] = ContextVar("request_priority", default=Priority.MOVEMENT)
request_listener: ContextVar[RequestListener | None] = ContextVar("request_listener", default=None)


class TokenBucket:
    def __init__(self, rate: float, capacity: float, clock: Clock, tokens: float | None = None):
        self.rate = rate
        self.capacity = capacity
        self.tokens = float(capacity if tokens is None else tokens)
        self._clock = clock
        self._last = clock.now()
        self._hold_until: datetime | None = None  # server window end: no refill before it, a full bucket after it

    def _refill(self) -> None:
        now = self._clock.now()
        if self._hold_until is not None:
            if now < self._hold_until:
                self._last = now
                return
            # The server's per-second window ended: it grants a fresh window, so we may too.
            self.tokens = float(self.capacity)
            self._last = self._hold_until
            self._hold_until = None
        elapsed = (now - self._last).total_seconds()
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self._last = now

    def wait_time(self) -> float:
        """Seconds until one token is available (0 if available now)."""
        self._refill()
        if self.tokens >= 1:
            return 0.0
        if self._hold_until is not None:
            return (self._hold_until - self._clock.now()).total_seconds()
        return (1 - self.tokens) / self.rate

    def take(self) -> None:
        self.tokens -= 1

    def drain(self) -> None:
        """Forget saved-up tokens, e.g. after the server said we went too fast."""
        self._refill()
        self.tokens = min(self.tokens, 0.0)

    def sync(self, available: float, window_end: datetime) -> None:
        """
        The server says at most `available` more requests fit before `window_end` (local time), after which it
        starts a fresh window. Only ever lowers our estimate, so stale or reordered responses cannot raise it.
        """
        self._refill()
        if window_end <= self._clock.now():
            return
        self.tokens = min(self.tokens, float(available))
        if self._hold_until is None or window_end > self._hold_until:
            self._hold_until = window_end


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
    headers = response.headers
    try:
        info = RateLimitInfo(int(headers["x-ratelimit-limit-per-second"]), int(headers["x-ratelimit-remaining"]),
                             _parse_iso(headers["x-ratelimit-reset"]))
    except (KeyError, ValueError):
        info = None
    if response.status_code == 429:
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


class ApiScheduler:
    def __init__(self, rate: float = 2.0, burst: float = 2.0, pool: float = 30.0, pool_period: float = 60.0,
                 clock: Clock | None = None, max_retries: int = 5, initial_pool: float = 0.0,
                 sync_margin: float = 0.1):
        """
        The server allows `rate` requests per second plus a separate burst pool of 30 requests per 60 seconds
        (`X-RateLimit-Limit-Burst`). We model that as two buckets: the per-second bucket is used first, and the pool
        only when it is empty. The pool refills continuously at `pool / pool_period` per second.

        The limit is shared with every other client on our IP, so each response's rate-limit headers correct the
        per-second estimate (`_observe`) and a 429 pauses exactly until the server's window ends. The server does not
        report the burst pool, so a new process cannot know whether another one just spent it: the pool starts at
        `initial_pool` (empty by default) and refills from there. Until the first response arrives, at most one
        request is in flight.

        :param rate: Sustained requests per second.
        :param burst: Capacity of the per-second bucket: requests that may go out back to back after an idle moment.
        :param pool: Size of the extra burst pool (0 disables it).
        :param pool_period: Seconds the pool takes to refill completely.
        :param max_retries: How many times a request answered with 429 is requeued before the 429 is returned.
        :param initial_pool: Pool tokens assumed at start. Pass `pool` when no other client used the API recently.
        :param sync_margin: Seconds added to server-reported times before relying on them (latency, clock jitter).
        """
        self._clock = clock or RealClock()
        self._bucket = TokenBucket(rate, burst, self._clock)
        self._pool = TokenBucket(pool / pool_period, pool, self._clock, min(initial_pool, pool)) if pool > 0 else None
        self._max_retries = max_retries
        self._margin = timedelta(seconds=sync_margin)
        self._heap: list[_Pending] = []
        self._seq = itertools.count()
        self._send_seq = itertools.count(1)
        self._recent_sends: list[tuple[int, datetime]] = []  # (send_seq, sent_at) of roughly the last two seconds
        self._has_work = asyncio.Event()
        self._responded = asyncio.Event()  # until the first response, one request at a time
        self._task: asyncio.Task | None = None
        self._in_flight: set[asyncio.Task] = set()
        self._paused_until: datetime | None = None
        self._sent = 0
        self._rate_limited = 0
        self._synced = False
        self._offset_samples: list[tuple[float, float]] = []  # (round trip, offset) in seconds, newest last
        self._offset = 0.0

    async def __aenter__(self) -> "ApiScheduler":
        self.start()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="api-scheduler")

    async def aclose(self) -> None:
        tasks = [t for t in (self._task, *self._in_flight) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._task = None
        for item in self._heap:
            if not item.future.done():
                item.future.set_exception(RuntimeError("scheduler closed"))
        self._heap.clear()

    async def submit(self, send: Callable[[], Awaitable[httpx.Response]], description: str = "") -> httpx.Response:
        """
        Queue a request and wait for its response.

        :param send: Sends the request; called once per attempt, so it must be safe to call again after a 429.
        :param description: Shown in status output, e.g. "POST /my/ships/X/orbit".
        """
        if self._task is None:
            raise RuntimeError("ApiScheduler is not running; use `async with` or call start()")
        future = asyncio.get_running_loop().create_future()
        self._push(_Pending(request_priority.get(), next(self._seq), send, future, description, self._clock.now()))
        listener = request_listener.get()
        if listener is not None:
            listener.on_queued(description)
        try:
            return await future  # cancelling the caller cancels the future; the dispatcher then skips it
        finally:
            if listener is not None:
                listener.on_finished()

    def stats(self) -> SchedulerStats:
        live = [p for p in self._heap if not p.future.done()]
        by_priority: dict[int, int] = {}
        for p in live:
            by_priority[p.priority] = by_priority.get(p.priority, 0) + 1
        now = self._clock.now()
        oldest = max(((now - p.queued_at).total_seconds() for p in live), default=0.0)
        pool_tokens = 0.0 if self._pool is None else self._pool.tokens
        return SchedulerStats(len(live), by_priority, len(self._in_flight), self._sent, self._rate_limited, oldest,
                              self._paused_until, pool_tokens, self._synced, self._offset)

    def _push(self, item: _Pending) -> None:
        heapq.heappush(self._heap, item)
        self._has_work.set()

    async def _run(self) -> None:
        while True:
            await self._has_work.wait()
            if self._paused_until is not None:
                await sleep_until(self._clock, self._paused_until)
                if self._paused_until is not None and self._paused_until <= self._clock.now():
                    self._paused_until = None  # a later 429 may have pushed it further while we slept
                continue
            if not self._responded.is_set() and self._in_flight:
                await self._responded.wait()
                continue
            wait = self._bucket.wait_time()
            if wait > 0 and self._pool is not None:
                wait = min(wait, self._pool.wait_time())
            if wait > 0:
                await self._clock.sleep(wait)
                continue  # re-check: the pause or the queue may have changed while sleeping
            while self._heap and self._heap[0].future.done():
                heapq.heappop(self._heap)  # caller gave up
            if not self._heap:
                self._has_work.clear()
                continue
            item = heapq.heappop(self._heap)  # best request at the moment the slot opened
            if self._bucket.wait_time() == 0:
                self._bucket.take()
            else:
                self._pool.take()
            item.sent_at = self._clock.now()
            item.send_seq = next(self._send_seq)
            self._recent_sends.append((item.send_seq, item.sent_at))
            task = asyncio.create_task(self._send(item))
            self._in_flight.add(task)
            task.add_done_callback(self._in_flight.discard)
            await asyncio.sleep(0)  # let the request start now, before a (fake) clock sleep moves time on

    async def _send(self, item: _Pending) -> None:
        self._sent += 1
        try:
            response = await item.send()
        except Exception as error:
            self._responded.set()
            if not item.future.done():
                item.future.set_exception(error)
            return
        self._responded.set()
        info = parse_rate_limit(response)
        if info is not None:
            self._observe(item, info)
        if response.status_code == 429 and item.attempts < self._max_retries:
            self._rate_limited += 1
            # Every request would be refused now, so pause the whole dispatcher, not just this request.
            resume = self._resume_time(response, info)
            if self._paused_until is None or resume > self._paused_until:
                self._paused_until = resume
            self._bucket.drain()
            if self._pool is not None:
                self._pool.drain()  # the server only answers 429 once its burst pool is empty
            item.attempts += 1
            item.priority = _RETRY_PRIORITY
            self._push(item)
            return
        if not item.future.done():
            item.future.set_result(response)

    def _observe(self, item: _Pending, info: RateLimitInfo) -> None:
        """
        Lower the per-second estimate to what the server reported. The server counted every request it had received
        up to this one, from any client on our IP, but not the ones we sent after it; those still count against the
        same window if they went out before it ends.
        """
        self._synced = True
        now = self._clock.now()
        sent_at = item.sent_at or now
        if info.remaining == info.limit_per_second - 1:
            # This request opened a fresh window, so the server handled it exactly one window before `reset`.
            midpoint = sent_at + (now - sent_at) / 2
            self._add_offset_sample((now - sent_at).total_seconds(),
                                    (info.reset - _WINDOW - midpoint).total_seconds())
        window_end = self._to_local(info.reset)
        self._recent_sends = [(seq, t) for seq, t in self._recent_sends if now - t < 2 * _WINDOW]
        sent_after = sum(1 for seq, t in self._recent_sends if seq > item.send_seq and t < window_end)
        self._bucket.sync(info.remaining - sent_after, window_end)

    def _to_local(self, server_time: datetime) -> datetime:
        return server_time - timedelta(seconds=self._offset) + self._margin

    def _add_offset_sample(self, round_trip: float, offset: float) -> None:
        if abs(offset) > _MAX_OFFSET:
            return
        self._offset_samples = (self._offset_samples + [(round_trip, offset)])[-20:]
        self._offset = min(self._offset_samples)[1]  # the fastest recent round trip pins the time best

    def _resume_time(self, response: httpx.Response, info: RateLimitInfo | None) -> datetime:
        now = self._clock.now()
        if info is not None and info.retry_after is not None:
            # Relative, so no clock offset is involved; counted from the response's arrival, which errs late.
            return now + timedelta(seconds=info.retry_after) + self._margin
        if info is not None:
            window_end = self._to_local(info.reset)
            if now < window_end <= now + 2 * _WINDOW:
                return window_end
        return now + timedelta(seconds=_retry_after_seconds(response))


def _retry_after_seconds(response: httpx.Response) -> float:
    try:
        return max(0.0, float(response.headers.get("retry-after", "1")))
    except ValueError:
        return 1.0
