"""The scheduler's base layer: its state, and syncing to the server's rate-limit headers."""
import asyncio
import logging
from collections import Counter
from datetime import datetime, timedelta

import httpx

from client.scheduler.bucket import Buckets
from client.scheduler.limits import _WINDOW, RateLimitInfo, SchedulerStats, _Pending, _retry_after_seconds
from client.scheduler.records import RequestObserver, RequestRecord, endpoint_template, split_description
from client.scheduler.request_queue import RequestQueue
from client.scheduler.server_clock import RecentSends, ServerClock
from runtime.clock import Clock, RealClock

_log = logging.getLogger(__name__)


class _SchedulerBase:
    """
    The scheduler's state and statistics, and what the server's rate-limit headers teach it: the
    per-second estimate, the server's clock offset and when a 429 ends.
    """

    def __init__(self, rate: float = 2.0, burst: float = 2.0, pool: float = 30.0, pool_period: float = 60.0,
                 clock: Clock | None = None, max_retries: int = 5, initial_pool: float = 0.0,
                 sync_margin: float = 0.1, background_share: float = 0.0):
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
        :param background_share: Share of contested slots BACKGROUND requests get (request_queue.py); 0: strict.
        """
        self._clock = clock or RealClock()
        self._buckets = Buckets(rate, burst, pool, pool_period, initial_pool, self._clock)
        self._server = ServerClock(timedelta(seconds=sync_margin))
        self._sends = RecentSends()
        self._queue = RequestQueue(background_share)
        self._max_retries = max_retries
        self._responded = asyncio.Event()  # until the first response, one request at a time
        self._task: asyncio.Task | None = None
        self._in_flight: set[asyncio.Task] = set()
        self._paused_until: datetime | None = None
        self._sent = self._rate_limited = 0
        self._observers: list[RequestObserver] = []

    def add_observer(self, observer: RequestObserver) -> None:
        """Call `observer(record)` for every attempt sent from now on (`RequestRecord`), e.g. to record usage."""
        self._observers.append(observer)

    def _report(self, item: _Pending, status: int | None) -> None:
        now = self._clock.now()
        sent = item.sent_at or now
        method, path = split_description(item.description)
        priority = item.priority if item.asked_priority is None else item.asked_priority
        record = RequestRecord(sent, method, endpoint_template(path), priority, item.source, status,
                               (now - sent).total_seconds(), (sent - (item.waiting_since or sent)).total_seconds())
        for observer in self._observers:
            try:
                observer(record)
            except Exception:
                _log.exception("request observer failed")

    def stats(self) -> SchedulerStats:
        live = self._queue.live()
        now = self._clock.now()
        oldest = max(((now - p.queued_at).total_seconds() for p in live), default=0.0)
        return SchedulerStats(len(live), dict(Counter(p.priority for p in live)), len(self._in_flight), self._sent,
                              self._rate_limited, oldest, self._paused_until, self._buckets.pool_tokens,
                              self._server.synced, self._server.offset)

    def _observe(self, item: _Pending, info: RateLimitInfo) -> None:
        """
        Lower the per-second estimate to what the server reported. The server counted every request it had received
        up to this one, from any client on our IP, but not the ones we sent after it; those still count against the
        same window if they went out before it ends.
        """
        now = self._clock.now()
        self._server.learn(item.sent_at or now, now, info)
        window_end = self._server.to_local(info.reset)
        sent_after = self._sends.sent_after(item, window_end, now)
        self._buckets.per_second.sync(info.remaining - sent_after, window_end)

    def _resume_time(self, response: httpx.Response, info: RateLimitInfo | None) -> datetime:
        now = self._clock.now()
        if info is not None and info.retry_after is not None:
            # Relative, so no clock offset is involved; counted from the response's arrival, which errs late.
            return now + timedelta(seconds=info.retry_after) + self._server.margin
        if info is not None:
            window_end = self._server.to_local(info.reset)
            if now < window_end <= now + 2 * _WINDOW:
                return window_end
        return now + timedelta(seconds=_retry_after_seconds(response))
