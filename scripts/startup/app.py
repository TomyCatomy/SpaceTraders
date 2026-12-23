"""`run_startup`: register (once), start the runtime on the run's database, and let the controller drive it to DONE."""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from actors.dispatcher import DispatcherPolicy
from client.client import API_BASE_URL
from runtime.clock import Clock
from runtime.store import StateStore
from scripts.startup.config import StartupConfig
from scripts.startup.controller import StartupController
from scripts.startup.policy import contract_rule
from scripts.startup.progress import Progress, load_progress
from scripts.startup.register import RegistrationError, ensure_agent_token
from scripts.startup.runtime import startup_runtime
from scripts.startup.serve import LOOPBACK, connected, serving_hq
from scripts.startup.waker import NextEvent, next_event_within


@dataclass
class StartupOptions:
    symbol: str
    faction: str
    token_file: Path
    db: Path  # the actor store (and the cache next to it): the run's whole state; one process per database
    report: Path  # the JSON report (and controller memory); a markdown summary goes next to it
    config: StartupConfig = field(default_factory=StartupConfig)
    account_token: str | None = field(default=None, repr=False)  # only needed for the first run (registration)
    serve_hq: tuple[str, int] | None = None  # (host, port) of the run's HQ (serve.py); default: any free local port


@dataclass
class RunHooks:
    """What tests inject instead of the real network, database and clock."""
    transport: httpx.AsyncBaseTransport | None = None
    base_url: str = API_BASE_URL
    clock: Clock | None = None
    store: StateStore | None = None
    rate_limited: bool = True
    next_event: NextEvent = next_event_within  # how the controller waits for events (waker.py)
    hq_transport: Callable[[Any], httpx.AsyncBaseTransport] | None = None  # for HQ's app; default: its socket
    hq_serving: Callable[[str], Awaitable[None]] | None = None  # awaited with HQ's base URL once it is bound


def initial_policy(cfg: StartupConfig) -> DispatcherPolicy:
    """Only used when the database holds no dispatcher yet: contracts from the very first scan."""
    return DispatcherPolicy(rules=[contract_rule(cfg).model_dump()], rescan_seconds=cfg.rescan_seconds)


def new_progress(options: StartupOptions) -> Progress:
    return Progress(agent=options.symbol.upper(), faction=options.faction, token_file=str(options.token_file),
                    db=str(options.db), target_credits=options.config.target_credits,
                    config=options.config.as_dict())


async def run_startup(options: StartupOptions, hooks: RunHooks | None = None) -> Progress:
    """
    Run (or resume) the startup of `options.symbol` until DONE. Idempotent: run the same command again after a crash
    or restart and it continues from the token file, the database and the report.
    """
    hooks = hooks or RunHooks()
    token = await ensure_agent_token(options.token_file, options.symbol, options.faction, options.account_token,
                                     transport=hooks.transport, base_url=hooks.base_url)
    store = hooks.store or StateStore.sqlite(options.db)
    progress = load_progress(options.report) or new_progress(options)
    progress.target_credits = options.config.target_credits
    progress.config = options.config.as_dict()
    async with startup_runtime(token, store, initial_policy(options.config), clock=hooks.clock,
                               transport=hooks.transport, base_url=hooks.base_url,
                               rate_limited=hooks.rate_limited) as rt:
        if rt.agent_symbol != options.symbol.upper():
            raise RegistrationError(f"{options.token_file} is the token of {rt.agent_symbol}, not {options.symbol}")
        controller = StartupController(rt, progress, options.config, options.report)
        async with serving_hq(rt, options.serve_hq or LOOPBACK) as (url, app):
            async with connected(rt, url, hooks.hq_transport and hooks.hq_transport(app)):
                if hooks.hq_serving:
                    await hooks.hq_serving(url)
                return await controller.run(hooks.next_event)
