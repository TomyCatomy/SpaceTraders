"""What responses teach about the server: its clock's offset from ours, and which of our requests it had seen."""
import itertools
from datetime import datetime, timedelta

from client.scheduler.limits import _MAX_OFFSET, _WINDOW, RateLimitInfo, _Pending


class ServerClock:
    """The server's rate-limiter clock as we know it: its offset from ours, pinned by the fastest round trips."""

    def __init__(self, margin: timedelta):
        self.margin = margin  # added to server-reported times before relying on them (latency, clock jitter)
        self.offset = 0.0  # server minus ours, in seconds
        self.synced = False  # a response with rate-limit headers has been seen
        self._samples: list[tuple[float, float]] = []  # (round trip, offset) in seconds, newest last

    def to_local(self, server_time: datetime) -> datetime:
        return server_time - timedelta(seconds=self.offset) + self.margin

    def learn(self, sent_at: datetime, now: datetime, info: RateLimitInfo) -> None:
        """A response that opened a fresh window was handled exactly one window before its `reset`."""
        self.synced = True
        if info.remaining == info.limit_per_second - 1:
            midpoint = sent_at + (now - sent_at) / 2
            self._add((now - sent_at).total_seconds(), (info.reset - _WINDOW - midpoint).total_seconds())

    def _add(self, round_trip: float, offset: float) -> None:
        if abs(offset) > _MAX_OFFSET:
            return  # nonsense
        self._samples = (self._samples + [(round_trip, offset)])[-20:]
        self.offset = min(self._samples)[1]  # the fastest recent round trip pins the time best


class RecentSends:
    """When each request went out (numbered in sending order), for roughly the last two seconds."""

    def __init__(self) -> None:
        self._seq = itertools.count(1)
        self._sends: list[tuple[int, datetime]] = []

    def record(self, item: _Pending, now: datetime) -> None:
        item.sent_at, item.send_seq = now, next(self._seq)
        self._sends.append((item.send_seq, now))

    def sent_after(self, item: _Pending, before: datetime, now: datetime) -> int:
        """How many requests went out after `item` and before `before` (local time)."""
        self._sends = [(seq, t) for seq, t in self._sends if now - t < 2 * _WINDOW]
        return sum(1 for seq, t in self._sends if seq > item.send_seq and t < before)
