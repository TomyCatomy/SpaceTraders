"""`serving_hq`: HQ's HTTP API (`hq.app.create_app`) over the startup run's own runtime, inside the same event loop."""
import asyncio
import contextlib
import logging
import socket
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI

from hq.app import create_app
from hq.services import HQServices
from scripts.startup.api import HqClient
from scripts.startup.runtime import StartupRuntime

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
LOOPBACK = ("127.0.0.1", 0)  # any free port


def parse_bind(text: str) -> tuple[str, int]:
    """`PORT` or `HOST:PORT` (host default 127.0.0.1). HQ has no authentication, so only local hosts are accepted."""
    host, _, port = text.rpartition(":")
    host = host or "127.0.0.1"
    if host not in LOCAL_HOSTS:
        raise ValueError(f"--serve-hq: {host!r} is not a local address; HQ has no authentication")
    return host, int(port)


def hq_services(rt: StartupRuntime) -> HQServices:
    """The run's objects as HQ's services (the same set `hq/services.py` `live_services` builds)."""
    return HQServices(dispatcher=rt.dispatcher, cache=rt.cache.reader, scheduler=rt.scheduler,
                      agent_symbol=rt.agent_symbol, clock=rt.clock, api_usage=rt.api_usage, budget=rt.budget)


class _EmbeddedServer(uvicorn.Server):
    """No signal handlers: the run's own Ctrl-C handling stays in charge."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@asynccontextmanager
async def serving_hq(rt: StartupRuntime, bind: tuple[str, int]) -> AsyncIterator[tuple[str, FastAPI]]:
    """Serve HQ on `bind` while the block runs (yields its base URL and the app).
    The socket is bound first, so a busy port fails before anything starts; requests wait in its backlog until the
    server runs. On exit the server stops (open `/events` streams are ended) before the runtime goes down."""
    sock = _listen(*bind)
    services = hq_services(rt)
    app = create_app(services=_provided(services))
    app.state.hq = services  # requests in process (tests) need not wait for the server's startup
    server = _EmbeddedServer(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=5))
    task = asyncio.create_task(server.serve([sock]))
    host, port = sock.getsockname()[:2]
    logging.getLogger("startup").info("serving HQ on http://%s:%s (no authentication)", host, port)
    try:
        yield f"http://{host}:{port}", app
    finally:
        server.should_exit = True
        await task
        sock.close()


@asynccontextmanager
async def connected(rt: StartupRuntime, url: str,
                    transport: httpx.AsyncBaseTransport | None = None) -> AsyncIterator[None]:
    """`rt.hq`: the client the controller sends its commands with, while the block runs."""
    rt.hq = HqClient(url, transport)
    try:
        yield
    finally:
        await rt.hq.close()


def _listen(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(128)
    sock.setblocking(False)
    return sock


def _provided(services: HQServices):
    @asynccontextmanager
    async def factory() -> AsyncIterator[HQServices]:
        yield services  # owned by the run, not by the app
    return factory
