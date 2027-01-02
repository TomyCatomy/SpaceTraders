"""`launched_hq`: the one way another program starts HQ inside its own process and event loop (the startup script). It
hands over `HQSettings` and then talks to HQ over HTTP only."""
import asyncio
import contextlib
import logging
import socket
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import uvicorn
from fastapi import FastAPI

from hq.app import close_event_streams, create_app
from hq.services import HQServices, Wiring, live_services
from hq.settings import HQSettings, ranked_from

__all__ = ["HQSettings", "LaunchedHQ", "Wiring", "launched_hq", "ranked_from"]


@dataclass
class LaunchedHQ:
    url: str  # where HQ's HTTP API is served
    app: FastAPI  # for tests that answer requests in process


@asynccontextmanager
async def launched_hq(settings: HQSettings, wiring: Wiring | None = None) -> AsyncIterator[LaunchedHQ]:
    """
    Run HQ on `settings` (`host`/`port`; port 0: any free one) while the block runs: `live_services` (which resumes
    every unfinished actor of `settings.db_path`) behind the HTTP API. The socket is bound first, so a busy port fails
    before anything starts. On exit open `/events` streams are ended, the server stops, then the actors.
    """
    sock = _listen(settings.host, settings.port)
    try:
        async with live_services(settings, wiring) as services, _served(services, settings, sock) as hq:
            yield hq
    finally:
        sock.close()


class _EmbeddedServer(uvicorn.Server):
    """No signal handlers: the launching program's own Ctrl-C handling stays in charge."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@asynccontextmanager
async def _served(services: HQServices, settings: HQSettings, sock: socket.socket) -> AsyncIterator[LaunchedHQ]:
    """Requests wait in the socket's backlog until the server runs."""
    app = create_app(services=_provided(services), settings=settings)
    app.state.hq = services  # requests in process need not wait for the server's startup
    server = _EmbeddedServer(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=5))
    task = asyncio.create_task(server.serve([sock]))
    host, port = sock.getsockname()[:2]
    logging.getLogger("hq").info("serving HQ on http://%s:%s (no authentication)", host, port)
    try:
        yield LaunchedHQ(f"http://{host}:{port}", app)
    finally:
        close_event_streams(app)  # the server waits for open responses
        server.should_exit = True
        await task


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
        yield services  # owned by `launched_hq`, not by the app
    return factory
