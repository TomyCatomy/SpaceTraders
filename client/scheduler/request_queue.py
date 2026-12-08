"""The queue of waiting requests: the best (lowest priority value, then oldest) first."""
import asyncio
import heapq
import itertools

from client.scheduler.limits import _Pending


class RequestQueue:
    def __init__(self) -> None:
        self._heap: list[_Pending] = []
        self._seq = itertools.count()
        self.has_work = asyncio.Event()

    def next_seq(self) -> int:
        return next(self._seq)

    def push(self, item: _Pending) -> None:
        heapq.heappush(self._heap, item)
        self.has_work.set()

    def pop_live(self) -> _Pending | None:
        """The best request whose caller still waits; None (and no work) if there is none."""
        while self._heap and self._heap[0].future.done():
            heapq.heappop(self._heap)  # caller gave up
        if not self._heap:
            self.has_work.clear()
            return None
        return heapq.heappop(self._heap)

    def live(self) -> list[_Pending]:
        return [p for p in self._heap if not p.future.done()]

    def fail_all(self, error: Exception) -> None:
        for item in self._heap:
            if not item.future.done():
                item.future.set_exception(error)
        self._heap.clear()
