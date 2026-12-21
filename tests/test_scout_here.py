"""A scouting probe never leaves a waypoint without reading it (unless the cache shows a read under a minute old),
and never-read shipyards come first in its rotation."""
from datetime import timedelta

from support.scout import market_get, shipyard_get, world, world_with_shipyard

from actors.fetch import FetchMarketState, FetchWaypointsState
from actors.scout import ScoutProbeState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

SYSTEM = "X1-TEST"
M1, M2, M3 = "X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"  # P1 starts at M1; M2 is the shipyard in world_with_shipyard


class Scene:
    """A FakeServer world and a cache holding the system's waypoints (and, if asked, reads made some time ago)."""

    def __init__(self, server: FakeServer):
        self.server, self.store = server, StateStore.in_memory()
        self.cache = SqlFetchCache(self.store.engine)

    async def run(self, state):
        final, _ = await run_actor(self.server, self.store, state, cache=lambda _: self.cache)
        return final

    async def prepare(self, read: dict[str, timedelta] | None = None) -> int:
        """Cache the waypoints; read each market of `read` that long before now (P2 at M4 stands in for the reader
        of M1: prices come only with a ship there). Returns where the scouting's requests begin in `server.calls`."""
        assert (await self.run(FetchWaypointsState(system=SYSTEM, max_age=None))).status is Status.DONE
        for market, ago in (read or {}).items():
            self.server.ships["P2"].location = market
            assert (await self.run(FetchMarketState(system=SYSTEM, waypoint=market, max_age=None))).fetched_at
            self.server.clock.advance(ago.total_seconds())
        self.server.ships["P2"].location = "X1-TEST-M4"
        return len(self.server.calls)

    def reads(self, since: int) -> list[str]:
        return [c for c in self.server.calls[since:] if c.endswith(("/market", "/shipyard"))]


def probe(markets: list[str], rounds: int = 1, **fields) -> ScoutProbeState:
    return ScoutProbeState(ship="P1", system=SYSTEM, markets=markets, max_rounds=rounds, **fields)


async def test_a_probe_at_an_unread_market_outside_its_share_reads_it_before_flying():
    scene = Scene(world())
    start = await scene.prepare()
    final = await scene.run(probe([M3]))
    assert final.status is Status.DONE and final.reads == 2
    assert scene.reads(start) == [market_get(M1), market_get(M3)]
    assert scene.cache.reader.market(M1).prices_at is not None  # read while there: priced


async def test_a_market_read_30_s_ago_is_left_without_a_read():
    scene = Scene(world())
    start = await scene.prepare({M1: timedelta(seconds=30)})  # by another probe: the cache's time counts
    final = await scene.run(probe([M3]))
    assert final.status is Status.DONE and scene.reads(start) == [market_get(M3)]


async def test_a_market_read_2_min_ago_is_read_again_before_leaving():
    scene = Scene(world())
    start = await scene.prepare({M1: timedelta(minutes=2)})
    final = await scene.run(probe([M3]))
    assert final.status is Status.DONE and scene.reads(start) == [market_get(M1), market_get(M3)]


async def test_a_market_of_its_share_where_it_stands_comes_first_whatever_the_order():
    scene = Scene(world())
    start = await scene.prepare({M3: timedelta(minutes=5)})
    final = await scene.run(probe([M3, M2, M1]))
    assert final.status is Status.DONE and final.reads == 3
    assert scene.reads(start) == [market_get(M1), market_get(M2), market_get(M3)]  # M1 here, then M2 never read


async def test_a_shipyard_where_it_stands_is_read_too_before_leaving():
    scene = Scene(at_the_shipyard())
    start = await scene.prepare()
    final = await scene.run(probe([M3]))
    assert final.status is Status.DONE and final.shipyard_reads == 1
    assert scene.reads(start) == [market_get(M2), shipyard_get(M2), market_get(M3)]
    assert scene.cache.reader.shipyard(M2).prices_at is not None


async def test_never_read_shipyards_come_before_never_read_markets():
    scene = Scene(world_with_shipyard())
    start = await scene.prepare({M1: timedelta(minutes=5)})
    final = await scene.run(probe([M3, M1, M2], shipyards=[M2]))
    # M1 (here) first, then the shipyard M2 (never read) before the nearer-in-order, never-read market M3.
    assert final.status is Status.DONE
    assert scene.reads(start) == [market_get(M1), market_get(M2), shipyard_get(M2), market_get(M3)]


async def test_a_parked_probe_starts_each_round_with_the_market_where_it_waited():
    scene = Scene(world())
    start = await scene.prepare()
    final = await scene.run(probe([M2, M1], rounds=2))
    assert final.status is Status.DONE and final.rounds == 2
    assert scene.reads(start) == [market_get(m) for m in [M1, M2, M2, M1]]  # round 2 begins at M2, where it ended


def at_the_shipyard() -> FakeServer:
    server = world_with_shipyard()
    server.ships["P1"].location = M2
    return server


def cache_with_waypoints(store: StateStore) -> SqlFetchCache:
    """A cache that knows the system's waypoints from the start (no request), so the first step can tell M2's
    market and shipyard need reading."""
    cache, server = SqlFetchCache(store.engine), at_the_shipyard()
    found = [Waypoint.model_validate(server._waypoint_json(w)) for w in server.waypoints.values()]
    cache.store(FetchWaypointsState(system=SYSTEM, result=found, fetched_at=server.clock.now(), complete=True,
                                    total=len(found)))
    return cache


async def test_reading_before_leaving_is_crash_safe():
    await assert_crash_safe(at_the_shipyard, lambda: probe([M3, M1], rounds=2), cache=cache_with_waypoints)
