"""Running a probe under HQ's ranking flag (it never ends by itself), with crashes."""
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from actors.fetch import FetchMarketState, FetchShipsState, FetchWaypointsState
from actors.market_rank import RankStore, RankWeights
from actors.scout import ScoutProbeState
from actors.scout.probe_state import QueuedRead
from client.client import Client
from harness.crash import make_api
from harness.fake_server import FakeServer
from harness.transport import Crash, CrashingTransport
from hq.ranking import Ranker
from runtime.actor import StepContext
from runtime.cache import CacheReader, SqlFetchCache
from runtime.state import BaseState
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.scout import add_probe, world

MARKETS = ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"]


class NoStations:
    """`StepContext.ranked` for a probe alone."""

    def floor(self) -> dict[str, int]:
        return {}


class Watched(CrashingTransport):
    """Notes that it crashed: the runner dies with it, and no one waits on the probe."""
    crashed = False

    async def handle_async_request(self, request):
        try:
            return await super().handle_async_request(request)
        except Crash:
            self.crashed = True
            raise


def ranked_world() -> FakeServer:
    return world()


def reads(*markets: str) -> list[QueuedRead]:
    return [QueuedRead(market=m) for m in markets]


def _asleep(state: BaseState) -> bool:
    return not state.queue and state.parked() is not None


async def run_ranked(server: FakeServer, state: BaseState | None = None, store: StateStore | None = None,
                     actor_id: str | None = None, transport: Watched | None = None,
                     steps: int | None = None, cache: SqlFetchCache | None = None) -> BaseState:
    """Run (or resume) a probe until its queue is empty and it sleeps; `steps`: give it that many turns first."""
    store = store or StateStore.in_memory()
    transport = transport or Watched(server)
    extra = {} if cache is None else {"cache": cache}
    ctx = StepContext(make_api(transport), server.clock, ranked=NoStations(), **extra)
    async with Supervisor(ctx, store) as supervisor:
        if state is not None:
            supervisor.add(state)
            actor_id = state.actor_id
        else:
            supervisor.resume_all()
        for turn in range(2000):
            if transport.crashed:
                raise Crash("crashed")
            live = supervisor.get(actor_id)
            if _asleep(live) and turn >= (steps or 0):
                return live
            await asyncio.sleep(0)
    raise AssertionError(f"the probe did not sleep: {supervisor.get(actor_id)}")


class Held(CrashingTransport):
    """Answers nothing while `held`: the step that asked stays in flight, as one waiting for its API slot."""

    def __init__(self, server: FakeServer):
        super().__init__(server)
        self.open, self.waiting = asyncio.Event(), 0
        self.open.set()

    async def handle_async_request(self, request):
        self.waiting += 1
        await self.open.wait()
        self.waiting -= 1
        return await super().handle_async_request(request)


@dataclass
class RankingRun:
    server: FakeServer
    supervisor: Supervisor
    ranker: Ranker
    store: RankStore
    reader: CacheReader
    ids: dict[str, str]
    wire: CrashingTransport | None = None

    def probe(self, ship: str) -> ScoutProbeState:
        return self.supervisor.get(self.ids[ship])

    async def until_asleep(self) -> None:
        for _ in range(2000):
            if not self.ranker.outbox.pending and all(_asleep(self.probe(ship)) for ship in self.ids):
                return
            await asyncio.sleep(0)
        raise AssertionError("the probes did not sleep")


async def _fill_cache(client: Client, cache: SqlFetchCache, server: FakeServer, priced: bool) -> None:
    """The waypoints, every market (`priced`: a ship stands at each) and the fleet."""
    supervisor_ctx = StepContext(client, server.clock, cache=cache)
    async with Supervisor(supervisor_ctx, StateStore.in_memory()) as supervisor:
        fetches = [FetchWaypointsState(system="X1-TEST", max_age=None)]
        for i, market in enumerate(MARKETS):
            if priced:
                server.add_ship(f"R{i}", market, status="DOCKED")
            fetches.append(FetchMarketState(system="X1-TEST", waypoint=market, max_age=None))
        fetches.append(FetchShipsState())
        for fetch in fetches:
            supervisor.add(fetch)
            await supervisor.wait(fetch.actor_id)


@asynccontextmanager
async def ranking_run(ships: list[str], weights: RankWeights, transport=CrashingTransport,
                      priced: bool = True) -> AsyncIterator[RankingRun]:
    """A ranked supervisor with sleeping lasting probes `ships` over `world()`'s markets M1-M3, prices 30 min old
    (`priced=False`: no market ever priced, the probes at Z9, which has none)."""
    server = world()
    for ship in ships[1:]:
        add_probe(server, ship, MARKETS[1])
    server.waypoints.pop("X1-TEST-M4")
    server.ships.pop("P2") if "P2" not in ships else None
    server.add_good(MARKETS[0], "COPPER", price=10)
    server.add_good(MARKETS[1], "COPPER", type="IMPORT", price=200)
    for ship in [] if priced else ships:
        add_probe(server, ship, "X1-TEST-Z9")
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    wire = transport(server)
    client, ranked = make_api(wire), RankStore(store.engine)
    await _fill_cache(client, cache, server, priced)
    server.clock.advance(1800)
    ctx = StepContext(client, server.clock, cache=cache, ranked=ranked)
    async with Supervisor(ctx, store) as supervisor:
        ids = {}
        for ship in ships:
            probe = ScoutProbeState(ship=ship, system="X1-TEST", markets=MARKETS, balanced=True)
            supervisor.add(probe)
            ids[ship] = probe.actor_id
        ranker = Ranker(store.engine, supervisor, server.clock, weights, ranked)
        run = RankingRun(server, supervisor, ranker, ranked, cache.reader, ids, wire)
        await run.until_asleep()
        yield run
