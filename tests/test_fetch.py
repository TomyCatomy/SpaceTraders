from datetime import timedelta

from actors.fetch import FetchAgentState, FetchMarketState, FetchShipState, FetchState, FetchWaypointsState
from actors.travel import TravelState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.fleet.ship import Ship
from runtime.actor import StepContext
from runtime.state import Status, state_from_json
from runtime.store import StateStore
from runtime.supervisor import Supervisor

WAYPOINTS = "/systems/X1-TEST/waypoints"


def world(fuel: int = 50) -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40, sells_fuel=False)
    server.add_ship("SHIP-1", "X1-TEST-A1", status="IN_ORBIT", fuel=fuel, fuel_capacity=100)
    return server


async def test_each_fetch_makes_one_call_and_returns_a_typed_result():
    server = world()
    ship, _ = await run_actor(server, StateStore.in_memory(), FetchShipState(ship="SHIP-1"))
    assert isinstance(ship.result, Ship) and ship.result.fuel.current == 50
    assert ship.fetched_at == server.clock.now() and not ship.from_cache
    waypoints, _ = await run_actor(server, StateStore.in_memory(), FetchWaypointsState(system="X1-TEST"))
    assert [w.symbol for w in waypoints.result] == ["X1-TEST-A1", "X1-TEST-B2"]
    market, _ = await run_actor(server, StateStore.in_memory(),
                                FetchMarketState(system="X1-TEST", waypoint="X1-TEST-A1"))
    assert [i.symbol for i in market.result.exchange] == ["FUEL"]
    agent, _ = await run_actor(server, StateStore.in_memory(), FetchAgentState())
    assert agent.result.credits == server.credits
    assert server.calls == ["GET /my/ships/SHIP-1", "GET " + WAYPOINTS, "GET " + WAYPOINTS + "/X1-TEST-A1/market",
                            "GET /my/agent"]


async def test_fetched_results_survive_a_store_round_trip():
    store = StateStore.in_memory()
    final, _ = await run_actor(world(), store, FetchShipState(ship="SHIP-1"))
    assert state_from_json(final.model_dump_json()) == final == store.get(final.actor_id)


async def test_fetch_failing_permanently_fails_at_once():
    final, calls = await run_actor(world(), StateStore.in_memory(),
                                   FetchMarketState(system="X1-TEST", waypoint="X1-TEST-B2"))
    assert final.status is Status.FAILED and final.error_code == 4001 and calls == 1


async def test_fetch_is_crash_safe():
    await assert_crash_safe(world, lambda: FetchShipState(ship="SHIP-1"))


# --- the cache hook ----------------------------------------------------------------------------------------------

class DictCache:
    """The simplest FetchCache: answers keyed by the request's kind and parameters."""

    def __init__(self):
        self.entries = {}
        self.lookups = 0

    @staticmethod
    def key(request: FetchState) -> tuple:
        return request.kind, *sorted(request.model_dump(include={"ship", "system", "waypoint"}).items())

    def lookup(self, request):
        self.lookups += 1
        return self.entries.get(self.key(request))

    def store(self, request):
        self.entries[self.key(request)] = (request.result, request.fetched_at)


async def run_with_cache(server: FakeServer, cache: DictCache, state):
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        supervisor.add(state)
        return await supervisor.wait(state.actor_id)


async def test_cache_answers_young_enough_requests_and_is_filled_by_fetches():
    server, cache, hour = world(), DictCache(), timedelta(hours=1)
    first = await run_with_cache(server, cache, FetchWaypointsState(system="X1-TEST", max_age=hour))
    assert not first.from_cache and len(cache.entries) == 1
    second = await run_with_cache(server, cache, FetchWaypointsState(system="X1-TEST", max_age=hour))
    assert second.from_cache and second.result == first.result and second.fetched_at == first.fetched_at
    assert server.calls == ["GET " + WAYPOINTS]

    server.clock.advance(2 * 3600)  # now too old for max_age: fetched again, and the cache refreshed
    third = await run_with_cache(server, cache, FetchWaypointsState(system="X1-TEST", max_age=hour))
    assert not third.from_cache and cache.entries[DictCache.key(third)][1] == server.clock.now()
    assert server.calls == ["GET " + WAYPOINTS] * 2


async def test_max_age_none_never_consults_the_cache():
    server, cache = world(), DictCache()
    await run_with_cache(server, cache, FetchShipState(ship="SHIP-1"))
    await run_with_cache(server, cache, FetchShipState(ship="SHIP-1"))
    assert cache.lookups == 0 and len(cache.entries) == 1
    assert server.calls == ["GET /my/ships/SHIP-1"] * 2


async def test_travel_uses_the_cache_without_changes():
    server, cache = world(fuel=100), DictCache()
    await run_with_cache(server, cache, TravelState(ship="SHIP-1", dest="X1-TEST-B2", dock=False))
    server.calls.clear()
    final = await run_with_cache(server, cache, TravelState(ship="SHIP-1", dest="X1-TEST-A1", dock=False))
    assert final.status is Status.DONE
    # The ship is always read fresh; the waypoints come from the cache.
    assert server.calls == ["GET /my/ships/SHIP-1", "POST /my/ships/SHIP-1/navigate"]
