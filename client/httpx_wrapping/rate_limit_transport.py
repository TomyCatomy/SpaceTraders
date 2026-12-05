import asyncio

import httpx

DEFAULT_MAX_PER_SECOND = 2.0
"""The API's sustained limit: it answers ``X-Ratelimit-Limit-Per-Second: 2`` (with a burst pool of 30)."""


class RateLimitTransport(httpx.AsyncBaseTransport):
    """Spaces requests out so no more than ``max_per_second`` start each second.

    Wraps another transport (a plain ``httpx.AsyncHTTPTransport`` by default), so it can sit in front of any
    transport, including ``httpx.MockTransport`` in tests.
    """

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None,
                 max_per_second: float = DEFAULT_MAX_PER_SECOND, **transport_kwargs) -> None:
        if max_per_second <= 0:
            raise ValueError("max_per_second must be positive")
        self._transport = transport or httpx.AsyncHTTPTransport(**transport_kwargs)
        self.interval = 1 / max_per_second
        self._next_start: float = 0
        self._lock = asyncio.Lock()

    async def _wait_for_slot(self) -> None:
        async with self._lock:
            loop = asyncio.get_running_loop()
            start = max(self._next_start, loop.time())
            self._next_start = start + self.interval
            delay = start - loop.time()
        if delay > 0:
            await asyncio.sleep(delay)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await self._wait_for_slot()
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._transport.aclose()
