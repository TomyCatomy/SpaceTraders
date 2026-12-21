"""Balanced scouting with the dispatcher: fair shares for probes idle together or arriving one by one, re-cuts when
one leaves, and crash safety of a re-cutting probe."""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from typing import Callable

from support.scout import GRID, add_probe, grid_coords, grid_world, world

from actors.automation import Rule
from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchWaypointsState
from actors.scout import ScoutProbeState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

MARKETS = sorted(grid_coords())


class Scouting:
    def __init__(self, server: FakeServer, supervisor: Supervisor, dispatcher: Dispatcher, cache: SqlFetchCache):
        self.server, self.supervisor, self.dispatcher, self.cache = server, supervisor, dispatcher, cache

    def probes(self) -> list[ScoutProbeState]:
        return [s for s in self.supervisor.running() if isinstance(s, ScoutProbeState) and s.markets]

    def shares(self) -> dict[str, list[str]]:
        return {p.ship: p.markets for p in self.probes()}

    def settled(self, ships: int) -> bool:
        """`ships` probes scout, every market exactly once."""
        shares = self.shares()
        return len(shares) == ships and sorted(m for share in shares.values() for m in share) == MARKETS

    async def until(self, condition: Callable[[], bool], steps: int = 30000) -> None:
        for _ in range(steps):
            if condition():
                return
            await asyncio.sleep(0)
        raise AssertionError(f"never happened; shares: {self.shares()}")


@asynccontextmanager
async def scouting(server: FakeServer):
    """The dispatcher with a `scout` rule, over a cache that already holds the system's waypoints."""
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    final, _ = await run_actor(server, store, FetchWaypointsState(system=GRID, max_age=None), cache=lambda _: cache)
    assert final.status is Status.DONE
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(ctx, store) as supervisor:
        dispatcher = Dispatcher(supervisor, DispatcherPolicy(rules=[Rule.starting("scout")], rescan_seconds=None))
        await dispatcher.start()
        yield Scouting(server, supervisor, dispatcher, cache)


def sizes(shares: dict[str, list[str]]) -> list[int]:
    return sorted(len(share) for share in shares.values())


async def test_probes_idle_together_get_equal_shares_and_finish_the_first_read_together():
    server = grid_world({"P1": f"{GRID}-G00", "P2": f"{GRID}-G01", "P3": f"{GRID}-G02"})  # all in one corner
    async with scouting(server) as run:
        await run.until(lambda: run.settled(3))
        assert sizes(run.shares()) == [4, 4, 4]
        await run.until(lambda: run.cache.reader.first_read(GRID).complete)
        assert all(p.recuts == 0 for p in run.probes())  # the first split was the final one
        # (FakeClock sums parallel sleeps, so compare work, not time.) Every market was read, by its probe. Twice
        # only: P3's start G02 (P2's market), read before P3 flew off, and each share's last market, where the next
        # round (already begun: FakeClock) starts without a flight.
        reads = Counter(call.split("/")[-2] for call in server.calls if call.endswith("/market"))
        assert set(reads) == set(MARKETS)
        assert {m for m, n in reads.items() if n > 1} <= {f"{GRID}-G02"} | {s[-1] for s in run.shares().values()}
        flights = {ship: [f for f in server.flights if f[0] == ship] for ship in run.shares()}
        assert all(len(f) <= 5 for f in flights.values())  # to its share, then through its 4 markets


async def test_probes_arriving_one_at_a_time_end_with_equal_shares():
    server = grid_world({"P1": f"{GRID}-G00"})
    async with scouting(server) as run:
        await run.until(lambda: run.settled(1))  # alone: every market
        for ship, where in [("P2", f"{GRID}-G32"), ("P3", f"{GRID}-G12")]:
            add_probe(server, ship, where)
            run.dispatcher.rescan()
            count = len(run.shares()) + 1
            await run.until(lambda: run.settled(count) and max(sizes(run.shares())) <= 12 // count + 1)
        assert sizes(run.shares()) == [4, 4, 4]
        assert {p.ship: p.recuts for p in run.probes()}["P1"] >= 2  # P1 gave up markets twice


async def test_a_probe_that_stops_hands_its_markets_back():
    server = grid_world({"P1": f"{GRID}-G00", "P2": f"{GRID}-G32", "P3": f"{GRID}-G12"})
    async with scouting(server) as run:
        await run.until(lambda: run.settled(3))
        leaving = next(p for p in run.probes() if p.ship == "P3")
        await run.supervisor.cancel(leaving.actor_id)
        run.dispatcher.rescan()
        await run.until(lambda: run.settled(2) and "P3" in run.supervisor.get(run.dispatcher.actor_id).held)
        assert sizes(run.shares()) == [6, 6]  # P3, cancelled, is held: not given a job again


async def test_a_balanced_probe_takes_markets_nobody_scouts_and_is_crash_safe():
    def order() -> ScoutProbeState:
        return ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M1", "X1-TEST-M2"], balanced=True,
                               max_rounds=2)

    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    final, _ = await run_actor(world(), store, order(), cache=lambda _: cache)
    assert final.status is Status.DONE and final.recuts == 1 and final.rounds == 2
    assert sorted(final.markets) == ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3", "X1-TEST-M4"]
    assert final.reads == 8  # the first round grew to every market once re-cut: 4 reads a round
    await assert_crash_safe(world, order, cache=lambda store: SqlFetchCache(store.engine))
