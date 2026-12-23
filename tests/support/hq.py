"""Shared helpers of the hq tests."""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from unittest.mock import patch

import httpx

from actors.dispatcher import Dispatcher, DispatcherPolicy
from client.scheduler import ApiScheduler
from harness.crash import make_api
from harness.fake_server import FakeServer
from hq.app import create_app
from hq.services import HQServices
from hq.settings import HQSettings
from runtime.actor import StepContext
from runtime.api_usage import ApiUsageReader, ApiUsageRecorder
from runtime.budget import Budget
from runtime.cache import CacheReader, SqlFetchCache
from runtime.clock import FakeClock
from runtime.events import EventBus
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from runtime.trade_settings import TradeSettings
from scripts.startup.api import HqClient
from support.dispatcher import settle, world


@dataclass
class HQ:
    http: httpx.AsyncClient
    server: FakeServer
    supervisor: Supervisor
    dispatcher: Dispatcher
    cache: SqlFetchCache
    app: Any = None
    budget: Budget | None = None

    async def settle(self) -> None:
        await settle(self.supervisor, self.dispatcher)


async def _inline(func, *args, **kwargs):
    return func(*args)


@contextmanager
def on_loop():
    """Run everything FastAPI would hand to a worker thread (sync routes, sync dependencies, sync handlers) on the
    event loop instead. On a thread, background actors keep running for as long as the thread takes, so how far they
    get before the request is served depends on the machine's load; and the in-memory test database is one connection
    shared by all threads, so a session closing (ROLLBACK) in a thread could undo a write the loop is making."""
    with patch("anyio.to_thread.run_sync", _inline):
        yield


@asynccontextmanager
async def running_hq(server: FakeServer | None = None, policy: DispatcherPolicy | None = None,
                     settings: HQSettings | None = None, with_scheduler: bool = False, store: StateStore | None = None,
                     with_budget: bool = False):
    """The app with test services: its lifespan runs the dispatcher on the FakeServer; requests go in over ASGI.
    With the scheduler, request usage is recorded into `store` (default: a new in-memory one), flushed on exit.
    With `with_budget` a Budget is wired in (`hq.budget`)."""
    services = _TestServices(server or world(ships=2), policy or DispatcherPolicy(rescan_seconds=None), with_scheduler,
                             store, with_budget)
    app = create_app(services=services.run, settings=settings)
    with on_loop():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
                hq = HQ(http, services.server, services.supervisor, services.dispatcher, services.cache, app,
                        services.budget)
                await hq.settle()
                yield hq


async def start_operation(hq: HQ, kind: str, ships: dict[str, list], params: dict | None = None) -> str:
    """`POST /operations` (expecting 201); the new operation's id."""
    response = await hq.http.post("/operations", json={"kind": kind, "ships": ships, "params": params or {}})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def park(hq: HQ, ship: str, waypoint: str, **params: Any) -> str:
    """A `station` operation that keeps `ship` at `waypoint` until stopped; its id."""
    return await start_operation(hq, "station", {"ship": [ship]}, {"waypoint": waypoint, "stay": True, **params})


class _TestServices:
    """The HQ services factory over a FakeServer and an in-memory store; keeps the supervisor and dispatcher."""

    def __init__(self, server: FakeServer, policy: DispatcherPolicy, with_scheduler: bool, store: StateStore | None,
                 with_budget: bool = False):
        self.server, self.policy, self.with_scheduler = server, policy, with_scheduler
        self.store = store or StateStore.in_memory()
        self.budget = Budget(self.store.engine, server.clock) if with_budget else None
        self.usage = ApiUsageRecorder(self.store.engine) if with_scheduler else None
        self.cache = SqlFetchCache(self.store.engine)

    @asynccontextmanager
    async def run(self):
        async with self._scheduler() as scheduler:
            ctx = StepContext(make_api(self.server.transport(), scheduler), self.server.clock, cache=self.cache,
                              budget=self.budget, trade_settings=TradeSettings(self.store.engine))
            async with Supervisor(ctx, self.store) as self.supervisor:
                self.dispatcher = Dispatcher(self.supervisor, self.policy)
                await self.dispatcher.start()
                yield HQServices(dispatcher=self.dispatcher, cache=self.cache.reader, scheduler=scheduler,
                                 clock=self.server.clock, budget=self.budget,
                                 trade_settings=ctx.trade_settings,
                                 api_usage=ApiUsageReader(self.store.engine, self.usage) if self.usage else None)

    @asynccontextmanager
    async def _scheduler(self):
        if not self.with_scheduler:
            yield None
            return
        scheduler = ApiScheduler(clock=self.server.clock)
        scheduler.add_observer(self.usage)
        scheduler.start()
        try:
            yield scheduler
        finally:
            await scheduler.aclose()
            self.usage.flush()


@asynccontextmanager
async def serving_cache(cache: CacheReader, now: datetime) -> AsyncIterator[HqClient]:
    """The startup script's client of an HQ with only `cache`, at `now`: for the routes that read nothing else."""
    app = create_app()
    app.state.hq = HQServices(dispatcher=None, cache=cache, events=EventBus(), clock=FakeClock(now))
    hq = HqClient("http://hq", httpx.ASGITransport(app))
    try:
        yield hq
    finally:
        await hq.close()
