"""The scheduler's base layer: its state, and syncing to the server's rate-limit headers."""
import asyncio
import itertools
from datetime import datetime, timedelta

import httpx

from client.scheduler.bucket import TokenBucket
from client.scheduler.limits import _MAX_OFFSET, _WINDOW, RateLimitInfo, SchedulerStats, _Pending, _retry_after_seconds
from runtime.clock import Clock, RealClock


class _SchedulerBase:
    """
    The scheduler's state and statistics, and what the server's rate-limit headers teach it: the
    per-second estimate, the server's clock offset and when a 429 ends.
    """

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
