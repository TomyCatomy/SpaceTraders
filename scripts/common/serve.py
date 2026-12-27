"""The launcher: start HQ through its one entry point (`hq/launch.py`) on the run's database, then talk to it over HTTP
like any client. The only module of the scripts that imports HQ."""
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from hq.launch import HQSettings, Wiring, launched_hq, ranked_from
from scripts.common.api import HqClient

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
LOOPBACK = ("127.0.0.1", 0)  # any free port


@dataclass
class Launch:
    """What HQ is started with."""
    db: str
    token: str
    game_url: str | None  # None: the official game API
    policy: dict[str, Any]  # used only when the database holds no dispatcher yet
    bind: tuple[str, int] = LOOPBACK
    # test stand-ins (see `RunHooks`)
    transport: httpx.AsyncBaseTransport | None = None
    clock: Any = None
    store: Any = None
    rate_limited: bool = True
    hq_transport: Callable[[Any], httpx.AsyncBaseTransport] | None = None
    hq_serving: Callable[[str], Awaitable[None]] | None = None
    client: type[HqClient] = HqClient  # a script's own reads go in a subclass


def parse_bind(text: str) -> tuple[str, int]:
    """`PORT` or `HOST:PORT` (host default 127.0.0.1). HQ has no authentication, so only local hosts are accepted."""
    host, _, port = text.rpartition(":")
    host = host or "127.0.0.1"
    if host not in LOCAL_HOSTS:
        raise ValueError(f"--serve-hq: {host!r} is not a local address; HQ has no authentication")
    return host, int(port)


@asynccontextmanager
async def running_hq(launch: Launch) -> AsyncIterator[HqClient]:
    """HQ runs (and serves `launch.bind`) while the block does; yields the client connected to it."""
    host, port = launch.bind
    settings = HQSettings(host=host, port=port, db_path=launch.db, agent_token=launch.token,
                          game_url=launch.game_url or HQSettings.game_url, initial_policy=launch.policy,
                          ranked_reads=launch.transport is None and ranked_from())  # a test's game: opt in
    wiring = Wiring(launch.transport, launch.clock, launch.store, launch.rate_limited)
    async with launched_hq(settings, wiring) as served:
        hq = launch.client(served.url, launch.hq_transport and launch.hq_transport(served.app))
        try:
            if launch.hq_serving:
                await launch.hq_serving(served.url)
            yield hq
        finally:
            await hq.close()
