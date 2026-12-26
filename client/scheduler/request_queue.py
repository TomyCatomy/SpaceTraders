"""The queue of waiting requests, and which one gets the next slot: by priority, with nothing left waiting for good."""
import asyncio
import heapq
import itertools
from datetime import datetime, timedelta

from client.scheduler.limits import _Pending
from client.scheduler.priority import Priority

MAX_WAIT = timedelta(seconds=60)  # a request older than this is overdue
OVERDUE_EVERY = 4  # while one is, every 4th slot goes to the oldest overdue request

_URGENT, _INCOME, _MOVEMENT, _BACKGROUND = range(4)  # the lanes, in order of priority


def _lane(priority: int) -> int:
    if priority >= Priority.BACKGROUND:
        return _BACKGROUND
    if priority < Priority.INCOME:
        return _URGENT
    return _MOVEMENT if priority >= Priority.MOVEMENT else _INCOME


class RequestQueue:
    """
    `background_share` 0 (the default) is strict priority, then arrival order: a lane that stays full starves those
    below it. With a share, slots go:

    1. to a 429 retry or a CRITICAL request;
    2. every OVERDUE_EVERY-th slot, to the oldest request waiting more than MAX_WAIT, whatever its priority;
    3. to AHEAD, then MOVEMENT (few, and a ship stands still until they are sent);
    4. to INCOME and BACKGROUND: while both wait, `background_share` of those slots to BACKGROUND.

    No class can starve: each request ages into step 2, which every other step leaves a quarter of the slots to.
    """

    def __init__(self, background_share: float = 0.0) -> None:
        if not 0.0 <= background_share <= 1.0:
            raise ValueError(f"background_share must be between 0 and 1, not {background_share}")
        self._share = background_share
        self._credit = 0.0
        self._since_overdue = 0
        self._lanes: list[list[_Pending]] = [[], [], [], []]
        self._seq = itertools.count()
        self.has_work = asyncio.Event()

    def next_seq(self) -> int:
        return next(self._seq)

    def push(self, item: _Pending) -> None:
        heapq.heappush(self._lanes[_lane(item.priority)], item)
        self.has_work.set()

    def pop_live(self, now: datetime) -> _Pending | None:
        """The next request whose caller still waits; None (and no work) if there is none."""
        for lane in self._lanes:
            while lane and lane[0].future.done():
                heapq.heappop(lane)  # caller gave up
        if not any(self._lanes):
            self.has_work.clear()
            return None
        if not self._share:
            return heapq.heappop(next(lane for lane in self._lanes if lane))
        return self._pop_fair(now)

    def _pop_fair(self, now: datetime) -> _Pending:
        urgent, income, movement, background = self._lanes
        if urgent and urgent[0].priority <= Priority.CRITICAL:
            return heapq.heappop(urgent)
        self._since_overdue += 1
        if self._since_overdue >= OVERDUE_EVERY and (old := self._overdue(now)) is not None:
            return old
        if urgent or movement:
            return heapq.heappop(urgent or movement)
        return heapq.heappop(self._shared(income, background))

    def _shared(self, income: list[_Pending], background: list[_Pending]) -> list[_Pending]:
        if not income or not background:
            return income or background
        self._credit += self._share
        if self._credit < 1.0 - 1e-9:
            return income
        self._credit -= 1.0
        return background

    def _overdue(self, now: datetime) -> _Pending | None:
        """Take out the longest-waiting request, if it has waited more than MAX_WAIT."""
        oldest = min(self.live(), key=lambda p: (p.queued_at, p.seq), default=None)
        if oldest is None or now - oldest.queued_at <= MAX_WAIT:
            return None
        lane = self._lanes[_lane(oldest.priority)]
        lane.remove(oldest)
        heapq.heapify(lane)
        self._since_overdue = 0
        if lane is self._lanes[_BACKGROUND]:
            self._credit = max(-1.0, self._credit - 1.0)  # it was one of the background's slots
        return oldest

    def live(self) -> list[_Pending]:
        return [p for lane in self._lanes for p in lane if not p.future.done()]

    def fail_all(self, error: Exception) -> None:
        for item in self.live():
            item.future.set_exception(error)
        for lane in self._lanes:
            lane.clear()
