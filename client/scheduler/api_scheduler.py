"""ApiScheduler: queueing and sending requests."""
import asyncio
import heapq
from typing import Awaitable, Callable, Self

import httpx

from client.scheduler.limits import _Pending, parse_rate_limit
from client.scheduler.priority import _RETRY_PRIORITY, request_listener, request_priority
from client.scheduler.sync import _SchedulerBase
from runtime.clock import sleep_until


class ApiScheduler(_SchedulerBase):
    """A process-wide priority queue of API requests within the server's rate limits (see `__init__`)."""

    async def __aenter__(self) -> Self:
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
