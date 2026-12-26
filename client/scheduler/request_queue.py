"""The queue of waiting requests: the best (lowest priority value, then oldest) first, with a share for background."""
import asyncio
import heapq
import itertools

from client.scheduler.limits import _Pending
from client.scheduler.priority import Priority


class RequestQueue:
    """
    Two lanes: BACKGROUND requests and everything more urgent. While both wait, `background_share` of the slots that
    ordinary work (INCOME and below) would take go to the background lane instead, so busy income actors cannot
    starve it. Requests more urgent than INCOME (CRITICAL, AHEAD, a 429 retry) always go first. 0 (the default) is
    strict priority. A slot with only one lane waiting goes to that lane and earns no credit.
    """

    def __init__(self, background_share: float = 0.0) -> None:
        if not 0.0 <= background_share <= 1.0:
            raise ValueError(f"background_share must be between 0 and 1, not {background_share}")
        self._share = background_share
        self._credit = 0.0
        self._front: list[_Pending] = []
        self._background: list[_Pending] = []
        self._seq = itertools.count()
        self.has_work = asyncio.Event()

    def next_seq(self) -> int:
        return next(self._seq)

    def push(self, item: _Pending) -> None:
        heapq.heappush(self._background if item.priority >= Priority.BACKGROUND else self._front, item)
        self.has_work.set()

    def pop_live(self) -> _Pending | None:
        """The next request whose caller still waits; None (and no work) if there is none."""
        for lane in (self._front, self._background):
            while lane and lane[0].future.done():
                heapq.heappop(lane)  # caller gave up
        if not self._front and not self._background:
            self.has_work.clear()
            return None
        return heapq.heappop(self._next_lane())

    def _next_lane(self) -> list[_Pending]:
        if not self._front or not self._background:
            return self._front or self._background
        if self._front[0].priority < Priority.INCOME:
            return self._front
        self._credit += self._share
        if self._credit < 1.0 - 1e-9:
            return self._front
        self._credit -= 1.0
        return self._background

    def live(self) -> list[_Pending]:
        return [p for p in (*self._front, *self._background) if not p.future.done()]

    def fail_all(self, error: Exception) -> None:
        for item in self.live():
            item.future.set_exception(error)
        self._front.clear()
        self._background.clear()
