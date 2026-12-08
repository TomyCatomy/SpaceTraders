"""A token bucket that can be synced to what the server reports."""
from datetime import datetime

from runtime.clock import Clock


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
        if not self._holding(now):
            elapsed = (now - self._last).total_seconds()
            if elapsed > 0:
                self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self._last = now

    def _holding(self, now: datetime) -> bool:
        """Whether the server's window is still on: no refill. Once it has ended, the bucket is full again."""
        if self._hold_until is None:
            return False
        if now < self._hold_until:
            return True
        # The server's per-second window ended: it grants a fresh window, so we may too.
        self.tokens = float(self.capacity)
        self._last, self._hold_until = self._hold_until, None
        return False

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


class Buckets:
    """The per-second bucket, used first, and the burst pool (if any), used only when the bucket is empty."""

    def __init__(self, rate: float, burst: float, pool: float, pool_period: float, initial_pool: float, clock: Clock):
        self.per_second = TokenBucket(rate, burst, clock)
        self.pool = TokenBucket(pool / pool_period, pool, clock, min(initial_pool, pool)) if pool > 0 else None

    def wait_time(self) -> float:
        """Seconds until a request may go out (0 if now)."""
        wait = self.per_second.wait_time()
        if wait > 0 and self.pool is not None:
            wait = min(wait, self.pool.wait_time())
        return wait

    def take(self) -> None:
        if self.per_second.wait_time() == 0:
            self.per_second.take()
        else:
            self.pool.take()

    def drain(self) -> None:
        self.per_second.drain()
        if self.pool is not None:
            self.pool.drain()  # the server only answers 429 once its burst pool is empty

    @property
    def pool_tokens(self) -> float:
        return 0.0 if self.pool is None else self.pool.tokens
