"""`run_expand`: reach HQ (a running one, or one started on the run's database) and let the controller drive."""
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from scripts.common.earning.reset import GAME_URL, next_reset
from scripts.common.progress import load_record
from scripts.common.runtime import Clock, HqRuntime, SystemClock
from scripts.common.serve import LOOPBACK, Launch, running_hq
from scripts.common.tokens import read_token
from scripts.common.waker import NextEvent, next_event_within
from scripts.expand.config import ExpandConfig
from scripts.expand.controller import ExpandController
from scripts.expand.haul import hauling
from scripts.expand.hq import ExpandHq
from scripts.expand.progress import ExpandProgress


class ExpandError(RuntimeError):
    """The run cannot start; the message never holds a token."""


@dataclass
class ExpandOptions:
    report: Path  # the JSON report (and controller memory); a markdown summary goes next to it
    hq_url: str | None = None  # an HQ that runs already; else one is started on `db`
    db: Path | None = None
    token_file: Path | None = None
    serve_hq: tuple[str, int] | None = None  # where the started HQ listens (default: any free local port)
    stay: bool = False  # keep HQ running (and earning) after everything is explored
    config: ExpandConfig = field(default_factory=ExpandConfig)


@dataclass
class ExpandHooks:
    """What tests inject instead of the real network, database and clock."""
    transport: httpx.AsyncBaseTransport | None = None
    base_url: str | None = None  # the game API (None: the official one)
    clock: Clock | None = None
    store: Any = None
    rate_limited: bool = True
    next_event: NextEvent = next_event_within
    hq_transport: Callable[[Any], httpx.AsyncBaseTransport] | None = None  # for the started HQ's app
    client_transport: httpx.AsyncBaseTransport | None = None  # for `hq_url`
    hq_serving: Callable[[str], Awaitable[None]] | None = None
    haul_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep


async def run_expand(options: ExpandOptions, hooks: ExpandHooks | None = None) -> ExpandProgress:
    """Run (or resume) until everything reachable is explored (`stay`: until killed)."""
    hooks = hooks or ExpandHooks()
    async with _connected(options, hooks) as hq:
        agent = await hq.agent()
        if agent is None:
            raise ExpandError("HQ has not read the agent")
        symbol = agent.agent.symbol
        progress = load_record(ExpandProgress, options.report) or ExpandProgress(agent=symbol)
        if progress.agent != symbol:
            raise ExpandError(f"{options.report} is the report of {progress.agent}, HQ runs {symbol}")
        progress.config = options.config.as_dict()
        progress.reset_at = await next_reset(hooks.base_url or GAME_URL, hooks.transport) or progress.reset_at
        progress.db = str(options.db) if options.db else None
        rt = HqRuntime(hq, hooks.clock or SystemClock(), symbol)
        controller = ExpandController(rt, progress, options.config, options.report, options.stay)
        async with hauling(hq, options.report, options.config, rt.clock, hooks.haul_sleep):
            return await controller.run(hooks.next_event)


@asynccontextmanager
async def _connected(options: ExpandOptions, hooks: ExpandHooks) -> AsyncIterator[ExpandHq]:
    if options.hq_url is not None:
        hq = ExpandHq(options.hq_url, hooks.client_transport)
        try:
            yield hq
        finally:
            await hq.close()
        return
    async with running_hq(_launch(options, hooks)) as hq:
        yield hq


def _launch(options: ExpandOptions, hooks: ExpandHooks) -> Launch:
    token = read_token(options.token_file) if options.token_file else None
    if options.db is None or token is None:
        raise ExpandError("give --hq, or --db with the --token-file of its agent")
    policy = {"rules": [], "rescan_seconds": options.config.rescan_seconds}  # only for a database without one
    return Launch(str(options.db), token, hooks.base_url, policy, options.serve_hq or LOOPBACK, hooks.transport,
                  hooks.clock, hooks.store, hooks.rate_limited, hooks.hq_transport, hooks.hq_serving, client=ExpandHq)
