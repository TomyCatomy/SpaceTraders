"""ApiScheduler: queueing and sending requests."""
import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Awaitable, Callable, Self

import httpx

from client.scheduler.limits import RateLimitInfo, _Pending, parse_rate_limit
from client.scheduler.priority import _RETRY_PRIORITY, request_listener, request_priority, request_source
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
        self._queue.fail_all(RuntimeError("scheduler closed"))

    async def submit(self, send: Callable[[], Awaitable[httpx.Response]], description: str = "") -> httpx.Response:
        """
        Queue a request and wait for its response.

        :param send: Sends the request; called once per attempt, so it must be safe to call again after a 429.
        :param description: Shown in status output, e.g. "POST /my/ships/X/orbit".
        """
        if self._task is None:
            raise RuntimeError("ApiScheduler is not running; use `async with` or call start()")
        future = asyncio.get_running_loop().create_future()
        now = self._clock.now()
        priority = request_priority.get()
        self._queue.push(_Pending(priority, self._queue.next_seq(), send, future, description, now,
                                  source=request_source.get(), asked_priority=priority, waiting_since=now))
        with _listened(description):
            return await future  # cancelling the caller cancels the future; the dispatcher then skips it

    async def _run(self) -> None:
        while True:
            await self._queue.has_work.wait()
            if await self._held_back():
                continue  # re-check: the pause or the queue may have changed while waiting
            item = self._queue.pop_live(self._clock.now())  # the best request at the moment the slot opened
            if item is not None:
                self._dispatch(item)
                await asyncio.sleep(0)  # let the request start now, before a (fake) clock sleep moves time on

    async def _held_back(self) -> bool:
        """Wait out a 429 pause, the first response, or the rate limit. True if it had to wait."""
        if self._paused_until is not None:
            return await self._wait_pause()
        if not self._responded.is_set() and self._in_flight:
            return await self._responded.wait()
        wait = self._buckets.wait_time()
        if wait > 0:
            await self._clock.sleep(wait)
        return wait > 0

    async def _wait_pause(self) -> bool:
        await sleep_until(self._clock, self._paused_until)
        if self._paused_until is not None and self._paused_until <= self._clock.now():
            self._paused_until = None  # a later 429 may have pushed it further while we slept
        return True

    def _dispatch(self, item: _Pending) -> None:
        self._buckets.take()
        self._sends.record(item, self._clock.now())
        task = asyncio.create_task(self._send(item))
        self._in_flight.add(task)
        task.add_done_callback(self._in_flight.discard)

    async def _send(self, item: _Pending) -> None:
        self._sent += 1
        try:
            response = await item.send()
        except Exception as error:
            self._responded.set()
            self._report(item, None)
            if not item.future.done():
                item.future.set_exception(error)
            return
        self._responded.set()
        self._report(item, response.status_code)
        self._answered(item, response)

    def _answered(self, item: _Pending, response: httpx.Response) -> None:
        info = parse_rate_limit(response)
        if info is not None:
            self._observe(item, info)
        if response.status_code == 429 and item.attempts < self._max_retries:
            self._retry(item, response, info)
        elif not item.future.done():
            item.future.set_result(response)

    def _retry(self, item: _Pending, response: httpx.Response, info: RateLimitInfo | None) -> None:
        """Every request would be refused now, so pause the whole dispatcher, not just this request; requeue it
        first."""
        self._rate_limited += 1
        resume = self._resume_time(response, info)
        if self._paused_until is None or resume > self._paused_until:
            self._paused_until = resume
        self._buckets.drain()
        item.attempts += 1
        item.priority = _RETRY_PRIORITY
        item.waiting_since = self._clock.now()
        self._queue.push(item)


@contextmanager
def _listened(description: str) -> Iterator[None]:
    """Tell the actor's request listener (if any) that a request is queued, and when it is done."""
    listener = request_listener.get()
    if listener is not None:
        listener.on_queued(description)
    try:
        yield
    finally:
        if listener is not None:
            listener.on_finished()
