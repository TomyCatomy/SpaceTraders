"""BuyShips: buying an order, leases, budgets, cached prices, crash safety."""
from datetime import timedelta

import pytest
from support.buy_ships import A1, HAULER, MINER, SURVEYOR, SYSTEM, Y1, Y2, _fetch, new_ships, sql_cache, world

from actors.buy_ships import (
    BUY_SHIPS_LEASE,
    BuyShipsState,
)
from actors.fetch import FetchShipsState, FetchShipyardState
from harness.crash import Crash, assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SHIPS_LIST_KEY
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

WAYPOINTS = f"/systems/{SYSTEM}/waypoints"


async def test_buys_the_order_at_the_cheapest_known_shipyards_with_the_probe():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(),
                                   BuyShipsState(order={MINER: 2, HAULER: 1}, ship="SHIP-2", system=SYSTEM))
    assert final.status is Status.DONE, final.last_error
    assert calls == len(server.calls)
    purchases = [c for c in server.calls if c == "POST /my/ships"]
    assert len(purchases) == 3
    # No price was known from afar, so miners come from the nearest shipyard selling them (Y1, 50 away).
    assert [(b.ship_type, b.shipyard, b.price, b.estimated) for b in final.bought] == [
        (MINER, Y1, 40_000, False), (MINER, Y1, 41_000, False), (HAULER, Y2, 70_000, False)]
    assert final.spent == 151_000 and final.skipped == {}
    assert new_ships(server) == {"TESTER-3": ("EXCAVATOR", Y1, "DOCKED"), "TESTER-4": ("EXCAVATOR", Y1, "DOCKED"),
                                 "TESTER-5": ("HAULER", Y2, "DOCKED")}
    assert server.snapshot()["credits"] == 300_000 - 151_000
    assert server.ships["SHIP-2"].location == Y2
    assert server.calls[:3] == ["GET /my/ships", f"GET {WAYPOINTS}", f"GET {WAYPOINTS}/{Y1}/shipyard"]
    # A shipyard is read again before each purchase (the price rises); the credits only once per visit.
    assert server.calls.count("GET /my/agent") == 2


async def test_picks_an_unleased_ship_and_claims_it():
    server = world()
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock)
    async with Supervisor(ctx, store) as supervisor:
        blocker = BuyShipsState(order={}, ship="SHIP-1")  # finishes at once; only to show the lease check
        assert ship_lease("SHIP-1") in blocker.claims() and BUY_SHIPS_LEASE in blocker.claims()
        state = BuyShipsState(order={SURVEYOR: 1})
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert final.ship == "SHIP-1"  # faster to Y1 than the probe
    assert final.system == SYSTEM and "GET /my/agent" in server.calls[:2]  # the system came from the headquarters
    assert [b.ship_type for b in final.bought] == [SURVEYOR]


async def test_lease_conflicts():
    server = world()
    ctx = StepContext(make_api(server.transport()), server.clock)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        supervisor.add(BuyShipsState(order={MINER: 1}, ship="SHIP-2"))
        from runtime.leases import LeaseConflict
        with pytest.raises(LeaseConflict):  # one order at a time
            supervisor.add(BuyShipsState(order={HAULER: 1}, ship="SHIP-1"))


async def test_stops_at_the_credit_reserve_and_the_budget():
    server = world(credits=160_000)
    final, _ = await run_actor(server, StateStore.in_memory(),
                               BuyShipsState(order={MINER: 2, HAULER: 2}, ship="SHIP-2", credit_reserve=20_000))
    assert final.status is Status.DONE, final.last_error
    assert [b.ship_type for b in final.bought] == [MINER, MINER]  # 79,000 left: a hauler (70,000) would break 20,000
    assert "reserve" in final.skipped[HAULER]
    assert server.credits == 160_000 - 81_000

    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(),
                               BuyShipsState(order={MINER: 3}, ship="SHIP-2", max_total_price=85_000))
    assert final.spent == 81_000 and "max_total_price" in final.skipped[MINER]


async def test_skips_a_type_not_sold_in_the_system():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(),
                               BuyShipsState(order={"SHIP_EXPLORER": 1, SURVEYOR: 1}, ship="SHIP-2"))
    assert final.status is Status.DONE
    assert "not sold" in final.skipped["SHIP_EXPLORER"] and [b.ship_type for b in final.bought] == [SURVEYOR]


async def test_cached_prices_choose_the_cheaper_shipyard():
    """With a known lower price at Y2 (seen by another ship), miners are bought there although Y1 is nearer."""
    server = world()
    store = StateStore.in_memory()
    cache = sql_cache(store)
    server.waypoints[Y2].shipyard[MINER].price = 30_000
    server.ships["SHIP-1"].location = Y2
    await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y2))
    server.ships["SHIP-1"].location = A1
    final, _ = await run_actor(server, store, BuyShipsState(order={MINER: 1}, ship="SHIP-2"),
                               cache=lambda _store: cache)
    assert [(b.shipyard, b.price) for b in final.bought] == [(Y2, 30_000)]


async def test_fleet_target_counts_ships_already_owned():
    server = world()
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, BuyShipsState(order={MINER: 1}, ship="SHIP-2"))
    assert len(final.bought) == 1
    again, _ = await run_actor(server, store, BuyShipsState(order={MINER: 2}, ship="SHIP-2", fleet_target=True))
    assert [b.ship_type for b in again.bought] == [MINER] and len(new_ships(server)) == 2


async def test_purchase_invalidates_the_cached_ship_list():
    server = world()
    store = StateStore.in_memory()
    cache = sql_cache(store)
    await _fetch(server, cache, FetchShipsState())
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY) is not None
    calls = []
    original = cache.invalidate_list
    cache.invalidate_list = lambda key: (calls.append(key), original(key))
    final, _ = await run_actor(server, store, BuyShipsState(order={SURVEYOR: 1}, ship="SHIP-2"),
                               cache=lambda _store: cache)
    assert final.status is Status.DONE and calls == [SHIPS_LIST_KEY]
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY) is None
    # Write-back (runtime/writeback.py): the purchase response's ship and agent are cached.
    (bought,) = final.bought
    cached = cache.reader.ship(bought.symbol)
    assert cached is not None and cached.fetched_at == server.clock.now()
    assert cache.reader.agent().value.credits == server.credits


def order() -> BuyShipsState:
    return BuyShipsState(order={MINER: 2, HAULER: 1}, ship="SHIP-2")


async def test_crash_safe():
    report = await assert_crash_safe(world, order)
    assert report.scenarios == 2 * report.reference_calls


async def test_crash_safe_with_sql_cache():
    await assert_crash_safe(world, order, cache=sql_cache)


async def test_crash_safe_picking_the_ship_itself():
    await assert_crash_safe(world, lambda: BuyShipsState(order={SURVEYOR: 1, MINER: 1}), cache=sql_cache)


async def test_a_purchase_whose_response_was_lost_is_counted_not_repeated():
    reference_server = world()
    reference, _ = await run_actor(reference_server, StateStore.in_memory(), order())
    first_purchase = reference_server.calls.index("POST /my/ships")
    server, store, state = world(), StateStore.in_memory(), order()
    with pytest.raises(Crash):
        await run_actor(server, store, state, crash_at=first_purchase, mode="after")
    assert len(new_ships(server)) == 1  # applied by the server, never seen by the actor
    resumed, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert resumed.status is Status.DONE, resumed.last_error
    assert len(new_ships(server)) == 3
    assert [(b.ship_type, b.estimated) for b in resumed.bought] == [(MINER, True), (MINER, False), (HAULER, False)]
    assert resumed.spent == reference.spent  # the lost one is estimated at its quote, which was the price paid


def at_y2() -> BuyShipsState:
    return BuyShipsState(order={MINER: 2, SURVEYOR: 1}, shipyard=Y2)


async def test_buys_everything_at_the_chosen_shipyard():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), at_y2())
    assert final.status is Status.DONE, final.last_error
    # Y1 is nearer and cheaper for miners, but the order names Y2; Y2 sells no surveyors.
    assert [(b.ship_type, b.shipyard, b.price) for b in final.bought] == [(MINER, Y2, 45_000), (MINER, Y2, 46_000)]
    assert final.skipped == {SURVEYOR: f"not sold at {Y2}"}
    assert final.system == SYSTEM and "GET /my/agent" not in server.calls[:2]  # the system came from the shipyard
    assert f"GET {WAYPOINTS}/{Y1}/shipyard" not in server.calls  # only the chosen shipyard is read


async def test_crash_safe_at_the_chosen_shipyard():
    await assert_crash_safe(world, at_y2, cache=sql_cache)


def _probe_flying_to_y1() -> FakeServer:
    """SHIP-2 in transit to Y1, named by its destination as the live API does (the FakeServer names the origin)."""
    server = world()
    probe = server.ships["SHIP-2"]
    probe.status, probe.origin, probe.location, probe.destination = "IN_TRANSIT", A1, Y1, Y1
    probe.departure, probe.arrival = server.clock.now(), server.clock.now() + timedelta(seconds=120)
    return server


async def test_a_presence_ship_still_flying_to_the_shipyard_waits_for_the_arrival():
    server = _probe_flying_to_y1()
    final, _ = await run_actor(server, StateStore.in_memory(), BuyShipsState(order={MINER: 1}, ship="SHIP-2"))
    assert final.status is Status.DONE, final.last_error
    assert [b.shipyard for b in final.bought] == [Y1] and server.ships["SHIP-2"].status == "DOCKED"


async def test_crash_safe_with_the_presence_ship_in_transit():
    await assert_crash_safe(_probe_flying_to_y1, lambda: BuyShipsState(order={MINER: 1}, ship="SHIP-2"))
