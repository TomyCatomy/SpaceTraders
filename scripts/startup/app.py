"""`run_startup`: register (once), start HQ on the run's database, and let the controller drive it to DONE."""
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from scripts.common.api import HqClient
from scripts.common.earning.reset import next_reset
from scripts.common.runtime import Clock, HqRuntime, SystemClock
from scripts.common.serve import LOOPBACK, Launch, running_hq
from scripts.common.waker import NextEvent, next_event_within
from scripts.startup.config import StartupConfig
from scripts.startup.controller import StartupController
from scripts.startup.policy import contract_rule
from scripts.startup.progress import Phase, Progress, load_progress
from scripts.startup.register import API_BASE_URL, RegistrationError, ensure_agent_token


@dataclass
class StartupOptions:
    symbol: str
    faction: str
    token_file: Path
    db: Path  # HQ's actor store (and the cache next to it): the run's whole state; one process per database
    report: Path  # the JSON report (and controller memory); a markdown summary goes next to it
    config: StartupConfig = field(default_factory=StartupConfig)
    account_token: str | None = field(default=None, repr=False)  # only needed for the first run (registration)
    serve_hq: tuple[str, int] | None = None  # (host, port) of the run's HQ (serve.py); default: any free local port
    hq_url: str | None = None  # an HQ that already runs; else one is started on `db`


@dataclass
class RunHooks:
    """What tests inject instead of the real network, database and clock."""
    transport: httpx.AsyncBaseTransport | None = None
    base_url: str = API_BASE_URL
    clock: Clock | None = None  # HQ's and the controller's
    store: Any = None  # HQ's actor store
    rate_limited: bool = True
    next_event: NextEvent = next_event_within  # how the controller waits for events (waker.py)
    hq_transport: Callable[[Any], httpx.AsyncBaseTransport] | None = None  # for HQ's app; default: its socket
    hq_serving: Callable[[str], Awaitable[None]] | None = None  # awaited with HQ's base URL once it is bound
    client_transport: httpx.AsyncBaseTransport | None = None  # for `hq_url`


def initial_policy(cfg: StartupConfig) -> dict[str, Any]:
    """Only used when the database holds no dispatcher yet: contracts from the very first scan."""
    return {"rules": [contract_rule(cfg).model_dump()], "rescan_seconds": cfg.rescan_seconds}


def new_progress(options: StartupOptions) -> Progress:
    return Progress(agent=options.symbol.upper(), faction=options.faction, token_file=str(options.token_file),
                    db=str(options.db), config=options.config.as_dict())


async def run_startup(options: StartupOptions, hooks: RunHooks | None = None) -> Progress:
    """
    Run (or resume) the startup of `options.symbol` until the home gate is complete (DONE). Idempotent: run the
    same command again after a crash or restart and it continues from the token file, the database and the report.
    """
    hooks = hooks or RunHooks()
    token = await register(options, hooks)
    progress = load_progress(options.report) or new_progress(options)
    if progress.phase is Phase.DONE:  # the gate is built: no HQ, no command
        return progress
    progress.config = options.config.as_dict()
    progress.reset_at = await next_reset(hooks.base_url, hooks.transport) or progress.reset_at
    async with _connected(options, hooks, token) as hq:
        agent = await hq.agent()
        if agent is None or agent.agent.symbol != options.symbol.upper():
            other = agent and agent.agent.symbol
            raise RegistrationError(f"{options.token_file} is the token of {other}, not {options.symbol}")
        rt = HqRuntime(hq, hooks.clock or SystemClock(), agent.agent.symbol)
        controller = StartupController(rt, progress, options.config, options.report)
        return await controller.run(hooks.next_event)


async def register(options: StartupOptions, hooks: RunHooks) -> str:
    """The agent's token, registering it on the first run."""
    return await ensure_agent_token(options.token_file, options.symbol, options.faction, options.account_token,
                                    transport=hooks.transport, base_url=hooks.base_url)


@asynccontextmanager
async def _connected(options: StartupOptions, hooks: RunHooks, token: str) -> AsyncIterator[HqClient]:
    if options.hq_url is None:
        async with running_hq(_launch(options, hooks, token)) as hq:
            yield hq
        return
    hq = HqClient(options.hq_url, hooks.client_transport)
    try:
        yield hq
    finally:
        await hq.close()


def _launch(options: StartupOptions, hooks: RunHooks, token: str) -> Launch:
    return Launch(str(options.db), token, hooks.base_url, initial_policy(options.config),
                  options.serve_hq or LOOPBACK, hooks.transport, hooks.clock, hooks.store, hooks.rate_limited,
                  hooks.hq_transport, hooks.hq_serving)
