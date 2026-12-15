"""
What the HQ app works with (`HQServices`) and how the real process builds it (`live_services`).

The app gets its services from a factory: an async context manager entered in the app's lifespan. Tests pass their
own (FakeServer, in-memory store, FakeClock); `python -m hq` uses `live_services(settings)`, which wires the real
client, scheduler, store, cache, supervisor and dispatcher, and tears them down in reverse order on shutdown.
"""
import importlib
import pkgutil
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field

import httpx

import actors
from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchAgentState
from client.agent import Agent
from client.client import API_BASE_URL, Client
from client.contracts import Contracts
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler
from client.systems import Systems
from hq.settings import HQSettings
from runtime.actor import StepContext
from runtime.api_usage import ApiUsageReader, ApiUsageRecorder
from runtime.budget import Budget
from runtime.cache import CacheReader, SqlFetchCache
from runtime.clock import Clock, RealClock
from runtime.events import EventBus
from runtime.store import StateStore
from runtime.supervisor import Supervisor


@dataclass
class HQServices:
    dispatcher: Dispatcher  # the domain object every command and actor view goes through (DispatcherControl)
    cache: CacheReader | None = None  # read-only views of the game-data cache; None: those endpoints answer 404
    scheduler: ApiScheduler | None = None  # for /health; None: not reported
    agent_symbol: str | None = None  # which agent /agent shows when the cache holds several
    clock: Clock = field(default_factory=RealClock)  # for age filters; use the actors' clock
    events: EventBus | None = None  # for GET /events; default: the dispatcher's (its supervisor's) bus
    api_usage: ApiUsageReader | None = None  # for /requests*; None: those endpoints answer 404
    budget: Budget | None = None  # for GET /budget and the attention items; None: no budget is wired (503)

    def __post_init__(self) -> None:
        if self.events is None:
            self.events = getattr(self.dispatcher, "events", None)


ServicesFactory = Callable[[], AbstractAsyncContextManager[HQServices]]


def import_actor_modules() -> None:
    """Import every module of the `actors` package, so every state kind and job kind is registered before stored
    actors are loaded or started by name."""
    for module in pkgutil.iter_modules(actors.__path__):
        importlib.import_module(f"actors.{module.name}")


class AgentTokenRejected(RuntimeError):
    pass


@asynccontextmanager
async def live_services(settings: HQSettings) -> AsyncIterator[HQServices]:
    """The real wiring. Checks the token (one GET /my/agent) and never registers a new agent."""
    if not settings.agent_token:
        raise AgentTokenRejected("SPACETRADERS_AGENT_TOKEN is not set (environment or HQ_ENV_FILE)")
    import_actor_modules()
    clock, store = RealClock(), StateStore.sqlite(settings.db_path)
    recorder = ApiUsageRecorder(store.engine)  # flushed every minute, and once more after the scheduler closed
    async with recorder.running(), ApiScheduler() as scheduler, _api(settings.agent_token, scheduler) as api:
        scheduler.add_observer(recorder)
        agent = await _checked_agent(api)
        cache = SqlFetchCache(store.engine, agent_symbol=agent.symbol)
        cache.store(FetchAgentState(result=agent, fetched_at=clock.now()))  # the token check's answer
        budget = Budget(store.engine, clock, working_cash=settings.working_cash)
        async with Supervisor(StepContext(api, clock, cache=cache, budget=budget), store) as supervisor:
            dispatcher = await _started_dispatcher(supervisor, settings)
            yield HQServices(dispatcher=dispatcher, cache=cache.reader, scheduler=scheduler,
                             agent_symbol=agent.symbol, clock=clock,
                             api_usage=ApiUsageReader(store.engine, recorder), budget=budget)


@asynccontextmanager
async def _api(token: str, scheduler: ApiScheduler) -> AsyncIterator[Client]:
    async with httpx.AsyncClient(base_url=API_BASE_URL, limits=httpx.Limits(max_connections=10)) as http:
        internal = InternalClient(http, scheduler)
        internal.set_auth_token(token)
        yield Client(internal, Agent(internal), Contracts(internal), Fleet(internal), Systems(internal))


async def _checked_agent(api: Client):
    try:
        return await api.agent.get_my_agent()
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 401:
            raise AgentTokenRejected("the agent token was rejected (401)") from None
        raise


async def _started_dispatcher(supervisor: Supervisor, settings: HQSettings) -> Dispatcher:
    policy = DispatcherPolicy.model_validate(settings.initial_policy) if settings.initial_policy else None
    dispatcher = Dispatcher(supervisor, policy)
    await dispatcher.start()
    return dispatcher
