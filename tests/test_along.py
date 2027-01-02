"""TravelTo with `trade`: it trades at the markets it visits anyway, never more, and survives a crash at any request."""
from support.trade import seed, seeded_quotes_cache, trip_world

from actors.along import RouteStopState
from actors.travel import TravelState
from harness.crash import assert_crash_safe, run_actor
from runtime.budget import Budget, BudgetSpec
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

A1, B1, S1 = "X1-TEST-A1", "X1-TEST-B1", "X1-TEST-S1"


def trip(**kwargs) -> TravelState:
    return TravelState(**{"ship": "SHIP-1", "dest": S1, "trade": True, **kwargs})


def cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


async def run(server, state=None, **kwargs):
    store = StateStore.in_memory()
    seed(cache(store), server)
    return await run_actor(server, store, state or trip(), cache=cache, **kwargs)


def trades(server) -> list[str]:
    return [c.rsplit("/", 1)[1] for c in server.calls if c.endswith(("/purchase", "/sell"))]


async def test_buys_at_the_start_and_sells_at_the_destination():
    server = trip_world()
    final, _ = await run(server)
    assert final.status is Status.DONE, final.last_error
    assert trades(server) == ["purchase"] * 3 + ["sell"] * 3 and final.lots == []
    assert server.snapshot()["cargo"] == {"SHIP-1": []} and server.credits == 100_000 + 30 * (100 - 10)
    assert not any(B1 in c for c in server.calls)  # no detour to the dearer buyer off the route
    assert server.snapshot()["ships"]["SHIP-1"][:2] == ("DOCKED", S1)


async def test_off_by_default():
    server = trip_world()
    await run(server, trip(trade=False))
    assert trades(server) == []


async def test_a_trip_ending_in_orbit_still_ends_in_orbit_and_never_sells_what_was_aboard():
    server = trip_world(cargo={"COPPER": 25, "FUEL": 2})
    final, _ = await run(server, trip(dock=False))
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["ships"]["SHIP-1"][:2] == ("IN_ORBIT", S1)
    assert dict(server.snapshot()["cargo"]["SHIP-1"]) == {"COPPER": 25, "FUEL": 2}
    assert server.credits == 100_000 + 13 * (100 - 10)  # the 13 free units


async def test_unfunded_it_just_flies():
    server, store = trip_world(), StateStore.in_memory()
    seed(cache(store), server)
    Budget(store.engine, server.clock).define(BudgetSpec(name="held", target=1_000_000, funding=9))
    final, _ = await run_actor(server, store, trip(), cache=cache, with_budget=True)
    assert final.status is Status.DONE, final.last_error
    assert trades(server) == [] and server.snapshot()["ships"]["SHIP-1"][1] == S1
    assert Budget(store.engine, server.clock).claims() == []


async def test_what_the_destination_no_longer_takes_is_sold_elsewhere_and_the_trip_goes_on():
    server, store = trip_world(), StateStore.in_memory()
    seed(cache(store), server)
    del server.waypoints[S1].goods["IRON"]
    final, _ = await run_actor(server, store, trip(), cache=cache)
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["cargo"] == {"SHIP-1": []} and server.snapshot()["ships"]["SHIP-1"][1] == S1
    assert server.credits > 100_000


async def test_trading_along_a_trip_is_crash_safe():
    report = await assert_crash_safe(trip_world, trip, cache=seeded_quotes_cache(trip_world), with_budget=True)
    assert report.expected_scenarios


async def test_other_traders_see_the_planned_sales():
    stop = RouteStopState(ship="SHIP-1", system="X1-TEST", here=A1, capacity=40,
                          lots=[{"good": "IRON", "units": 10, "sell_at": S1, "bought_at": A1}])
    assert [(f.market, f.units) for f in stop.route_flows()] == [(S1, -10)]


def refusing_world():
    server = trip_world()
    del server.waypoints[S1].goods["IRON"]
    return server


async def test_selling_elsewhere_is_crash_safe():
    await assert_crash_safe(refusing_world, trip, cache=seeded_quotes_cache(trip_world))
