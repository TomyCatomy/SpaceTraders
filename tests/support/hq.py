"""Shared helpers of the hq tests."""
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from actors.dispatcher import Dispatcher, DispatcherPolicy
from client.scheduler import ApiScheduler
from harness.crash import make_api
from harness.fake_server import FakeServer
from hq.app import create_app
from hq.services import HQServices
from hq.settings import HQSettings
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.dispatcher import settle, world


@dataclass
class HQ:
    http: httpx.AsyncClient
    server: FakeServer
    supervisor: Supervisor
    dispatcher: Dispatcher
    cache: SqlFetchCache
    app: Any = None

    async def settle(self) -> None:
        await settle(self.supervisor, self.dispatcher)


@asynccontextmanager
async def running_hq(server: FakeServer | None = None, policy: DispatcherPolicy | None = None,
                     settings: HQSettings | None = None, with_scheduler: bool = False):
    """The app with test services: its lifespan runs the dispatcher on the FakeServer; requests go in over ASGI."""
    server = server or world(ships=2)
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    holder: dict = {}

    @asynccontextmanager
    async def services():
        scheduler = ApiScheduler(clock=server.clock) if with_scheduler else None
        if scheduler is not None:
            scheduler.start()
        try:
            ctx = StepContext(make_api(server.transport(), scheduler), server.clock, cache=cache)
            async with Supervisor(ctx, store) as supervisor:
                dispatcher = Dispatcher(supervisor, policy or DispatcherPolicy(rescan_seconds=None))
                await dispatcher.start()
                holder.update(supervisor=supervisor, dispatcher=dispatcher)
                yield HQServices(dispatcher=dispatcher, cache=cache.reader, scheduler=scheduler, clock=server.clock)
        finally:
            if scheduler is not None:
                await scheduler.aclose()

    app = create_app(services=services, settings=settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
            hq = HQ(http, server, holder["supervisor"], holder["dispatcher"], cache, app)
            await hq.settle()
            yield hq
