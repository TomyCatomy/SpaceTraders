"""An endless ASGI response streamed in process, all by callbacks on the event loop (no I/O, no real waits), so
`support.idle` still sees when nothing is left to run."""
import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx


async def streamed(app: Any, request: httpx.Request) -> httpx.Response:
    """A GET answered by `app`, its body read while the app is still sending it."""
    chunks: asyncio.Queue[bytes | None] = asyncio.Queue()
    status: asyncio.Future = asyncio.get_running_loop().create_future()
    gone = asyncio.Event()
    messages = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> dict:
        if messages:
            return messages.pop()
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            status.set_result((message["status"], message["headers"]))
            return
        chunks.put_nowait(message.get("body", b""))
        if not message.get("more_body"):
            chunks.put_nowait(None)

    task = asyncio.create_task(app(_scope(request), receive, send))
    code, headers = await status
    return httpx.Response(code, headers=headers, stream=_Body(chunks, gone, task))


def _scope(request: httpx.Request) -> dict:
    url = request.url
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": request.method,
            "scheme": url.scheme, "path": url.path, "raw_path": url.path.encode(), "query_string": url.query,
            "headers": [(k.lower(), v) for k, v in request.headers.raw], "server": (url.host, url.port),
            "client": ("127.0.0.1", 123), "root_path": ""}


class _Body(httpx.AsyncByteStream):
    def __init__(self, chunks: asyncio.Queue, gone: asyncio.Event, task: asyncio.Task):
        self._chunks, self._gone, self._task = chunks, gone, task

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while (chunk := await self._chunks.get()) is not None:
            yield chunk

    async def aclose(self) -> None:
        self._gone.set()
        self._task.cancel()
        await asyncio.wait({self._task})
