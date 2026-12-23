"""The demo's `HQServices`: wired like `hq.services.live_services`, over the DemoServer and a temporary database."""
import asyncio
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from actors.dispatcher import Dispatcher, DispatcherPolicy
from client.agent import Agent
from client.client import Client
from client.contracts import Contracts
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler
from client.systems import Systems
from hq.services import HQServices, import_actor_modules
from runtime.actor import StepContext
from runtime.api_usage import ApiUsageReader, ApiUsageRecorder
from runtime.budget import Budget
from runtime.cache import SqlFetchCache
from runtime.clock import RealClock
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from scripts.ui_demo.history import seed_history
from scripts.ui_demo.scenario import keep_waiting_claim, run_scenario
from scripts.ui_demo.seed_cache import seed_cache
from scripts.ui_demo.world import AGENT, build_world

WORKING_CASH = 200_000


@asynccontextmanager
async def demo_services() -> AsyncIterator[HQServices]:
    import_actor_modules()
    with tempfile.TemporaryDirectory(prefix="ui-demo-", ignore_cleanup_errors=True) as tmp:
        clock, store = RealClock(), StateStore.sqlite(Path(tmp) / "state.db")
        server = build_world(clock)
        recorder = ApiUsageRecorder(store.engine)
        scheduler = ApiScheduler(rate=20.0, burst=20.0, pool=200.0, initial_pool=200.0, clock=clock)
        async with recorder.running(), scheduler, _api(server, scheduler) as api:
            scheduler.add_observer(recorder)
            cache = SqlFetchCache(store.engine, agent_symbol=AGENT)
            seed_cache(cache, server, clock.now())
            budget = Budget(store.engine, clock, working_cash=WORKING_CASH)
            async with Supervisor(StepContext(api, clock, cache=cache, budget=budget), store) as supervisor:
                dispatcher = Dispatcher(supervisor, DispatcherPolicy(rescan_seconds=60))
                await dispatcher.start()
                operations = await run_scenario(supervisor, dispatcher)
                await seed_history(supervisor, dispatcher, cache, store, operations, server)
                claim = asyncio.create_task(keep_waiting_claim(budget, server, operations["gate"]))
                try:
                    yield HQServices(dispatcher=dispatcher, cache=cache.reader, scheduler=scheduler,
                                     agent_symbol=AGENT, clock=clock,
                                     api_usage=ApiUsageReader(store.engine, recorder), budget=budget)
                finally:
                    claim.cancel()


@asynccontextmanager
async def _api(server, scheduler: ApiScheduler) -> AsyncIterator[Client]:
    async with httpx.AsyncClient(base_url="https://fake.test/v2", transport=server.transport()) as http:
        internal = InternalClient(http, scheduler)
        internal.set_auth_token("demo")
        yield Client(internal, Agent(internal), Contracts(internal), Fleet(internal), Systems(internal))
