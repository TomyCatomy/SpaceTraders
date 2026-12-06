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
    def __init__(self, rate: float, capacity: float, clock: Clock):
        self.rate = rate
        self.capacity = capacity
        self.tokens = float(capacity)
        self._clock = clock
        self._last = clock.now()

    def _refill(self) -> None:
        now = self._clock.now()
        elapsed = (now - self._last).total_seconds()
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self._last = now

    def wait_time(self) -> float:
        """Seconds until one token is available (0 if available now)."""
        self._refill()
        return 0.0 if self.tokens >= 1 else (1 - self.tokens) / self.rate

    def take(self) -> None:
        self.tokens -= 1

    def drain(self) -> None:
        """Forget saved-up tokens, e.g. after the server said we went too fast."""
        self._refill()
        self.tokens = min(self.tokens, 0.0)


@dataclass(order=True)
class _Pending:
    priority: int
    seq: int
    send: Callable[[], Awaitable[httpx.Response]] = field(compare=False)
    future: asyncio.Future = field(compare=False)
    description: str = field(compare=False)
    queued_at: datetime = field(compare=False)
    attempts: int = field(default=0, compare=False)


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


class ApiScheduler:
    def __init__(self, rate: float = 2.0, burst: float = 2.0, pool: float = 30.0, pool_period: float = 60.0,
                 clock: Clock | None = None, max_retries: int = 5):
        """
        The server allows `rate` requests per second plus a separate burst pool of 30 requests per 60 seconds
        (`X-RateLimit-Limit-Burst`). We model that as two buckets: the per-second bucket is used first, and the pool
        only when it is empty. The pool refills continuously at `pool / pool_period` per second.

        :param rate: Sustained requests per second.
        :param burst: Capacity of the per-second bucket: requests that may go out back to back after an idle moment.
        :param pool: Size of the extra burst pool (0 disables it).
        :param pool_period: Seconds the pool takes to refill completely.
        :param max_retries: How many times a request answered with 429 is requeued before the 429 is returned.
        """
        self._clock = clock or RealClock()
        self._bucket = TokenBucket(rate, burst, self._clock)
        self._pool = TokenBucket(pool / pool_period, pool, self._clock) if pool > 0 else None
        self._max_retries = max_retries
        self._heap: list[_Pending] = []
        self._seq = itertools.count()
        self._has_work = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._in_flight: set[asyncio.Task] = set()
        self._paused_until: datetime | None = None
        self._sent = 0
        self._rate_limited = 0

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
                              self._paused_until, pool_tokens)

    def _push(self, item: _Pending) -> None:
        heapq.heappush(self._heap, item)
        self._has_work.set()

    async def _run(self) -> None:
        while True:
            await self._has_work.wait()
            if self._paused_until is not None:
                await sleep_until(self._clock, self._paused_until)
                self._paused_until = None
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
            task = asyncio.create_task(self._send(item))
            self._in_flight.add(task)
            task.add_done_callback(self._in_flight.discard)

    async def _send(self, item: _Pending) -> None:
        self._sent += 1
        try:
            response = await item.send()
        except Exception as error:
            if not item.future.done():
                item.future.set_exception(error)
            return
        if response.status_code == 429 and item.attempts < self._max_retries:
            self._rate_limited += 1
            # Every request would be refused now, so pause the whole dispatcher, not just this request.
            retry_after = _retry_after_seconds(response)
            resume = self._clock.now() + timedelta(seconds=retry_after)
            if self._paused_until is None or resume > self._paused_until:
                self._paused_until = resume
            self._bucket.drain()
            if self._pool is not None:
                self._pool.drain()
            item.attempts += 1
            item.priority = _RETRY_PRIORITY
            self._push(item)
            return
        if not item.future.done():
            item.future.set_result(response)


def _retry_after_seconds(response: httpx.Response) -> float:
    try:
        return max(0.0, float(response.headers.get("retry-after", "1")))
    except ValueError:
        return 1.0
