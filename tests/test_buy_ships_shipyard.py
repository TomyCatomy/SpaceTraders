"""Shipyards in the fake and the cache; picking the presence ship and counting types."""
from datetime import timedelta

import httpx
import pytest
from support.buy_ships import A1, HAULER, MINER, SURVEYOR, SYSTEM, T0, Y1, Y2, _fetch, world

from actors.buy_ships import (
    BuyShipsState,
    count_types,
    offer_signature,
    pick_presence,
    remaining,
    ship_signature,
)
from actors.fetch import FetchShipyardState
from harness.crash import make_api
from models.fleet.actions import PurchaseShipResponse
from models.systems.shipyard import Shipyard
from runtime.cache import SqlFetchCache
from runtime.leases import ship_lease
from runtime.store import StateStore


async def test_shipyard_shows_ships_only_with_a_ship_there_and_purchase_needs_presence_and_credits():
    server = world(credits=50_000)
    game = make_api(server.transport())
    far = await game.systems.get_shipyard(SYSTEM, Y1)
    assert [t.type for t in far.shipTypes] == [MINER, SURVEYOR] and far.ships is None and far.transactions is None
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await game.fleet.purchase_ship(MINER, Y1)
    assert refused.value.response.json()["error"]["code"] == 4245  # no ship of ours there
    server.ships["SHIP-2"].location = Y1
    near = await game.systems.get_shipyard(SYSTEM, Y1)
    assert [(s.type, s.purchasePrice) for s in near.ships] == [(MINER, 40_000), (SURVEYOR, 25_000)]
    assert [m.symbol for m in near.ships[0].mounts] == ["MOUNT_MINING_LASER_I"]
    bought = await game.fleet.purchase_ship(MINER, Y1)
    assert isinstance(bought, PurchaseShipResponse)
    assert (bought.transaction.shipType, bought.transaction.price, bought.agent.credits) == (MINER, 40_000, 10_000)
    assert bought.ship.nav.waypointSymbol == Y1 and bought.ship.nav.status == "DOCKED"
    assert ship_signature(bought.ship) == offer_signature(near.ships[0])
    with pytest.raises(httpx.HTTPStatusError) as poor:
        await game.fleet.purchase_ship(MINER, Y1)
    assert poor.value.response.json()["error"]["code"] == 4216
    with pytest.raises(httpx.HTTPStatusError) as unsold:
        await game.fleet.purchase_ship(HAULER, Y1)
    assert unsold.value.response.json()["error"]["code"] == 4605
    assert "TESTER-3" in [s.symbol for s in await game.fleet.get_ships()]
    yards = await game.systems.list_waypoints(SYSTEM, traits="SHIPYARD")
    assert [w.symbol for w in yards] == [Y1, Y2]


def test_shipyard_model_matches_the_live_shape():
    """A trimmed copy of a live X1-DG43 shipyard read (with a ship there)."""
    part = {"name": "n", "description": "d", "condition": 1, "integrity": 1, "requirements": {"power": 1}, "quality": 1}
    shipyard = Shipyard.model_validate({
        "symbol": "X1-DG43-H55", "shipTypes": [{"type": MINER}, {"type": SURVEYOR}], "modificationsFee": 100,
        "transactions": [{"waypointSymbol": "X1-DG43-H55", "shipSymbol": MINER, "shipType": MINER, "price": 41467,
                          "agentSymbol": "TEACUP", "timestamp": "2026-12-06T15:56:59.090Z"}],
        "ships": [{"type": MINER, "name": "Mining Drone", "description": "d", "supply": "HIGH", "activity": "GROWING",
                   "purchasePrice": 42931,
                   "frame": {**part, "symbol": "FRAME_DRONE", "moduleSlots": 3, "mountingPoints": 2,
                             "fuelCapacity": 80},
                   "reactor": {**part, "symbol": "REACTOR_CHEMICAL_I", "powerOutput": 15},
                   "engine": {**part, "symbol": "ENGINE_IMPULSE_DRIVE_I", "speed": 9},
                   "modules": [{"symbol": "MODULE_CARGO_HOLD_I", "name": "n", "description": "d", "capacity": 15,
                                "requirements": {"slots": 1}}],
                   "mounts": [{"symbol": "MOUNT_MINING_LASER_I", "name": "n", "description": "d", "strength": 3,
                               "requirements": {"crew": 1}}],
                   "crew": {"required": 0, "capacity": 0}}]})
    assert shipyard.ships[0].modules[0].capacity == 15 and shipyard.transactions[0].price == 41467


async def test_cache_keeps_ship_prices_across_price_less_reads():
    server = world()
    cache = SqlFetchCache(StateStore.in_memory().engine)
    server.ships["SHIP-2"].location = Y1
    priced = await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y1))
    server.ships["SHIP-2"].location = A1
    server.clock.advance(300)
    bare = await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y1))
    await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y2))
    reader = cache.reader

    view = reader.shipyard(Y1)
    assert view.fetched_at == bare.fetched_at and view.prices_at == priced.fetched_at
    assert [s.purchasePrice for s in view.shipyard.ships] == [40_000, 25_000]  # kept from the priced read
    assert cache.lookup(FetchShipyardState(system=SYSTEM, waypoint=Y1))[0].ships is None  # the latest read, as is
    assert reader.shipyards(SYSTEM) == [Y1, Y2]
    assert reader.shipyards_selling(MINER, SYSTEM) == [Y1, Y2] and reader.shipyards_selling(HAULER) == [Y2]
    assert [(p.shipyard, p.purchase_price) for p in reader.ship_prices(MINER)] == [(Y1, 40_000)]  # Y2: never priced
    assert reader.ship_prices(MINER, since=priced.fetched_at + timedelta(seconds=1)) == []
    assert set(reader.ship_specs(SYSTEM)) == {MINER, SURVEYOR}
    assert reader.shipyard(Y2).prices_at is None

    # An older read (a retried step) changes nothing; a newer priced one replaces the prices.
    stale = FetchShipyardState(system=SYSTEM, waypoint=Y1, result=priced.result, fetched_at=T0 - timedelta(days=1))
    cache.store(stale)
    assert reader.shipyard(Y1).fetched_at == bare.fetched_at
    server.ships["SHIP-2"].location = Y1
    server.waypoints[Y1].shipyard[MINER].price = 39_000
    await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y1))
    assert reader.ship_prices(MINER)[0].purchase_price == 39_000


def _spot(waypoint, x, y, speed=30, role="COMMAND", system=SYSTEM, signature="s"):
    from actors.buy_ships import Spot
    return Spot(system=system, waypoint=waypoint, x=x, y=y, speed=speed, role=role, signature=signature)


def test_pick_presence_prefers_the_soonest_unleased_ship_and_satellites_on_a_tie():
    s = BuyShipsState(order={MINER: 1}, system=SYSTEM, coords={Y1: (30, 40)})
    s.fleet = {"FAST": _spot(A1, 0, 0, speed=30), "PROBE": _spot(A1, 0, 0, speed=9, role="SATELLITE"),
               "THERE": _spot(Y1, 30, 40, speed=9), "ELSEWHERE": _spot("X2-B-1", 30, 40, system="X2-B")}
    assert pick_presence(s, Y1, {}) == "THERE"
    assert pick_presence(s, Y1, {ship_lease("THERE"): ["other"]}) == "FAST"
    s.fleet["FAST"] = _spot(A1, 0, 0, speed=9)
    assert pick_presence(s, Y1, {ship_lease("THERE"): ["other"]}) == "PROBE"  # same time: the satellite
    assert pick_presence(s, Y1, {ship_lease(x): ["other"] for x in ("THERE", "FAST", "PROBE")}) is None


def test_types_are_counted_from_known_types_then_signatures():
    sigs = {MINER: "drone|laser", SURVEYOR: "drone|surveyor"}
    ships = {"A": "drone|laser", "B": "drone|laser", "C": "drone|surveyor", "D": "frigate"}
    assert count_types(ships, sigs) == {MINER: 2, SURVEYOR: 1}
    assert count_types(ships, sigs, known_types={"D": HAULER}) == {MINER: 2, SURVEYOR: 1, HAULER: 1}
    s = BuyShipsState(order={MINER: 3, SURVEYOR: 1}, before=["A"], signatures=sigs,
                      fleet={sym: _spot(A1, 0, 0, signature=sig) for sym, sig in ships.items()})
    assert remaining(s) == {MINER: 2}  # A existed before; B and C are new
    s.fleet_target = True
    assert remaining(s) == {MINER: 1}  # the fleet has A and B
