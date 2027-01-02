"""
What the HQ app works with (`HQServices`) and how the real process builds it (`live_services`).

The app gets them from a factory, a context manager entered in its lifespan: tests pass their own; `python -m hq` uses
`live_services(settings)`, the real wiring, torn down in reverse.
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
from actors.market_rank import RankStore
from actors.timed_reads import Board
from client.agent import Agent
from client.client import Client
from client.contracts import Contracts
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler
from client.systems import Systems
from hq.ranking import Ranker, ranking_service
from hq.settings import HQSettings
from hq.timed_reads import TimedReads, TimedSettings
from runtime.actor import StepContext
from runtime.api_usage import ApiUsageReader, ApiUsageRecorder
from runtime.budget import Budget
from runtime.cache import CacheReader, SqlFetchCache
from runtime.clock import Clock, RealClock
from runtime.events import EventBus
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from runtime.trade_settings import TradeSettings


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
    trade_settings: TradeSettings | None = None  # for /settings/trading
    timed: TimedReads | None = None  # for /scouting/wanted
    ranking: Ranker | None = None  # /scouting/ranking (None: not ranked)

    def __post_init__(self) -> None:
        if self.events is None:
            self.events = getattr(self.dispatcher, "events", None)


ServicesFactory = Callable[[], AbstractAsyncContextManager[HQServices]]


def import_actor_modules() -> None:
    """Import every module of the `actors` package, so every state kind and job kind is registered before stored
    actors are loaded or started by name."""
    for module in pkgutil.iter_modules(actors.__path__):
        importlib.import_module(f"actors.{module.name}")


class AgentTokenRejected(RuntimeError): ...


@dataclass
class Wiring:
    """What tests put in place of the real network, database, clock and rate limit."""
    transport: httpx.AsyncBaseTransport | None = None
    clock: Clock | None = None
    store: StateStore | None = None
    rate_limited: bool = True


@asynccontextmanager
async def live_services(settings: HQSettings, wiring: Wiring | None = None) -> AsyncIterator[HQServices]:
    """The real wiring. Checks the token (one GET /my/agent), never registers an agent."""
    wiring = wiring or Wiring()
    if not settings.agent_token:
        raise AgentTokenRejected("SPACETRADERS_AGENT_TOKEN is not set (environment or HQ_ENV_FILE)")
    import_actor_modules()
    clock = wiring.clock or RealClock()
    store = wiring.store or StateStore.sqlite(settings.db_path)
    recorder = ApiUsageRecorder(store.engine)  # flushed every minute, and once more after the scheduler closed
    async with recorder.running(), _scheduler(wiring.rate_limited, clock, recorder,
                                                   settings.background_share) as scheduler, \
            _api(settings, scheduler, wiring.transport) as api:
        agent = await _checked_agent(api)
        cache = SqlFetchCache(store.engine, agent_symbol=agent.symbol)
        cache.store(FetchAgentState(result=agent, fetched_at=clock.now()))  # the token check's answer
        budget, trading = Budget(store.engine, clock), TradeSettings(store.engine)
        context = StepContext(api, clock, cache=cache, budget=budget, trade_settings=trading, errands=Board(),
                              ranked=RankStore(store.engine) if settings.ranked_reads else None)
        async with Supervisor(context, store) as supervisor:
            try:
                dispatcher = await _started_dispatcher(supervisor, settings)
                limits = TimedSettings.of(settings.timed_per_minute, settings.timed_lead, settings.timed_max_errands)
                timed = TimedReads(context.errands, api, cache, supervisor, clock, limits)
                ranking = ranking_service(settings.ranking, store.engine, context, supervisor)
                async with timed.running(), ranking as ranker:
                    yield HQServices(dispatcher=dispatcher, cache=cache.reader, scheduler=scheduler, budget=budget,
                                     agent_symbol=agent.symbol, clock=clock, trade_settings=trading, timed=timed,
                                     api_usage=ApiUsageReader(store.engine, recorder), ranking=ranker)
            finally:
                supervisor.events.close()  # ends the dispatcher's lending task (and any other subscriber)


@asynccontextmanager
async def _scheduler(rate_limited: bool, clock: Clock, recorder: ApiUsageRecorder,
                     background_share: float) -> AsyncIterator[ApiScheduler | None]:
    if not rate_limited:  # tests only
        yield None
        return
    async with ApiScheduler(clock=clock, background_share=background_share) as scheduler:
        scheduler.add_observer(recorder)
        yield scheduler


@asynccontextmanager
async def _api(settings: HQSettings, scheduler: ApiScheduler | None,
               transport: httpx.AsyncBaseTransport | None) -> AsyncIterator[Client]:
    internal = InternalClient.to(settings.game_url, scheduler, transport)
    try:
        internal.set_auth_token(settings.agent_token)
        yield Client(internal, Agent(internal), Contracts(internal), Fleet(internal), Systems(internal))
    finally:
        await internal.aclose()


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
