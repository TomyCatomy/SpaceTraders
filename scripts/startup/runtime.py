"""The runtime the startup controller drives: HQ's wiring (`hq/services.py` `live_services`) in this process."""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx

from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchAgentState
from client.agent import Agent
from client.client import API_BASE_URL, Client
from client.contracts import Contracts
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler
from client.systems import Systems
from hq.services import import_actor_modules
from runtime.actor import StepContext
from runtime.api_usage import ApiUsageReader, ApiUsageRecorder
from runtime.budget import Budget
from runtime.cache import SqlFetchCache
from runtime.clock import Clock, RealClock
from runtime.store import StateStore
from runtime.supervisor import Supervisor


@dataclass
class StartupRuntime:
    """What the controller works with: the same objects HQ holds (`HQServices`), all in this process."""
    supervisor: Supervisor
    dispatcher: Dispatcher
    cache: SqlFetchCache
    clock: Clock
    agent_symbol: str
    scheduler: ApiScheduler | None = None
    budget: Budget | None = None
    api_usage: ApiUsageReader | None = None  # for HQ's /requests* when the run serves HQ


@asynccontextmanager
async def startup_runtime(token: str, store: StateStore, policy: DispatcherPolicy, *, clock: Clock | None = None,
                          transport: httpx.AsyncBaseTransport | None = None, base_url: str = API_BASE_URL,
                          rate_limited: bool = True, working_cash: int = 0) -> AsyncIterator[StartupRuntime]:
    """
    Scheduler (unless `rate_limited` is false: tests) -> client -> one GET /my/agent (seeds the cache) -> cache ->
    Supervisor -> Dispatcher, which resumes every unfinished actor stored in `store` (so a restart carries on where
    the last process stopped) and uses `policy` only when no dispatcher is stored yet. Request usage is recorded into
    the store's `api_usage` table, as HQ does. The budget (`working_cash`: the cash it keeps for trading while a ranked
    claim is not fully funded) is wired in like HQ's.
    """
    import_actor_modules()
    clock = clock or RealClock()
    recorder = ApiUsageRecorder(store.engine)
    async with recorder.running(), _scheduler(rate_limited, clock, recorder) as scheduler, \
            _api(token, scheduler, transport, base_url) as api:
        agent = await api.agent.get_my_agent()
        cache = SqlFetchCache(store.engine, agent_symbol=agent.symbol)
        cache.store(FetchAgentState(result=agent, fetched_at=clock.now()))
        budget = Budget(store.engine, clock, working_cash=working_cash)
        async with Supervisor(StepContext(api, clock, cache=cache, budget=budget), store) as supervisor:
            dispatcher = Dispatcher(supervisor, policy)
            try:
                await dispatcher.start()
                yield StartupRuntime(supervisor, dispatcher, cache, clock, agent.symbol, scheduler, budget,
                                     ApiUsageReader(store.engine, recorder))
            finally:
                supervisor.events.close()  # ends the dispatcher's lending task (and any other subscriber)


@asynccontextmanager
async def _scheduler(rate_limited: bool, clock: Clock,
                     recorder: ApiUsageRecorder) -> AsyncIterator[ApiScheduler | None]:
    if not rate_limited:
        yield None
        return
    async with ApiScheduler(clock=clock) as scheduler:
        scheduler.add_observer(recorder)
        yield scheduler


@asynccontextmanager
async def _api(token: str, scheduler: ApiScheduler | None, transport: httpx.AsyncBaseTransport | None,
               base_url: str) -> AsyncIterator[Client]:
    async with httpx.AsyncClient(base_url=base_url, transport=transport,
                                 limits=httpx.Limits(max_connections=10)) as http:
        internal = InternalClient(http, scheduler)
        internal.set_auth_token(token)
        yield Client(internal, Agent(internal), Contracts(internal), Fleet(internal), Systems(internal))
