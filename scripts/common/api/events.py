"""The script's reader of HQ's `GET /events` (Server-Sent Events): it only needs to know when to look again."""
import asyncio
import json
import logging

import httpx
from pydantic import BaseModel

LAGGED = "lagged"
QUEUE = 1000  # events kept for a controller busy with its tick; more than that and it only needs to resync
RECONNECT_SECONDS = 1.0
TIMEOUT = httpx.Timeout(120.0)  # HQ sends a keep-alive every 15 s
log = logging.getLogger("scripts")


class HqEvent(BaseModel):
    type: str
    parent_id: str | None = None


class HqEvents:
    """One `/events` stream of the given types, reconnected if it drops. `async with` it (entering waits for HQ's
    opening snapshot, so no later event is missed), then `await get()`."""

    def __init__(self, http: httpx.AsyncClient, types: list[str]):
        self._http, self._params = http, [("type", t) for t in types]
        self._queue: asyncio.Queue[HqEvent | None] = asyncio.Queue(QUEUE)
        self._ready = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def __aenter__(self) -> "HqEvents":
        self._task = asyncio.create_task(self._read())
        try:
            await self._ready.wait()
        except asyncio.CancelledError:  # killed while connecting: `__aexit__` will not run
            await self.__aexit__()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        self._task.cancel()
        await asyncio.wait({self._task})

    async def get(self) -> HqEvent | None:
        """The next event; None when the stream ended (HQ is stopping, or the connection dropped)."""
        return await self._queue.get()

    async def _read(self) -> None:
        while True:
            try:
                await self._stream()
            except httpx.HTTPError as error:
                log.warning("HQ's event stream: %s", type(error).__name__)
            self._ready.set()  # HQ does not stream: the controller still looks every tick
            self._put(None)
            await asyncio.sleep(RECONNECT_SECONDS)

    async def _stream(self) -> None:
        async with self._http.stream("GET", "/events", params=self._params, timeout=TIMEOUT) as response:
            response.raise_for_status()
            kind = data = None
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    kind = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    data = line.removeprefix("data: ")
                elif not line and kind:
                    self._take(kind, data)
                    kind = None

    def _take(self, kind: str, data: str) -> None:
        if kind == "snapshot":  # the opening one (and after `lagged`): the stream is on
            self._ready.set()
        else:
            self._put(HqEvent.model_validate(json.loads(data)))

    def _put(self, event: HqEvent | None) -> None:
        if self._queue.full():
            while not self._queue.empty():
                self._queue.get_nowait()
            self._queue.put_nowait(HqEvent(type=LAGGED))
        self._queue.put_nowait(event)
