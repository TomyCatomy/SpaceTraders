"""Trade prospects rank a route by its repeating cycle: buy -> sell plus the way back (and the return jump)."""
import math

import pytest
from support.jump import HOME, NB, T0, seed_gates, two_systems
from support.prospects import cache_ship, trade_world

from actors.prospect import ShipSpec
from actors.prospect.opportunities import NoShipPosition, UnknownShip, trade_prospects
from actors.routing import fuel_cost, travel_seconds
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

SHIP = ShipSpec(speed=30, cargo=40, fuel_capacity=400)
F1, F2 = "X1-TEST-F1", "X1-TEST-F2"


def reader_of(server):
    return seed_gates(SqlFetchCache(StateStore.in_memory().engine), server).reader


def near_and_far():
    """FOOD A1 -> B1 (20 apart) earns a little less per trip than GEMS F1 -> F2 (500 apart)."""
    server = trade_world()
    server.add_waypoint(F1, 0, 400)
    server.add_waypoint(F2, 500, 400)
    server.add_good(F1, "GEMS", "EXPORT", price=20, volume=10)
    server.add_good(F2, "GEMS", "IMPORT", price=125, volume=10, sell=120)
    return server


def by_good(found):
    return {t.plan.good: t for t in found}


def test_a_far_route_ranks_below_a_near_one_with_slightly_less_profit_per_trip():
    found = trade_prospects(reader_of(near_and_far()), T0, SHIP, kind="intra")
    near, far = by_good(found)["FOOD"], by_good(found)["GEMS"]
    assert far.leg_profit > near.leg_profit  # the far route pays more per trip ...
    assert far.leg_seconds > 10 * near.leg_seconds and far.return_seconds > 10 * near.return_seconds
    assert near.credits_per_hour > far.credits_per_hour  # ... but takes much longer, there and back
    assert [t.plan.good for t in found] == ["FOOD", "GEMS"]


def test_per_hour_is_the_profit_of_a_cycle_over_the_cycle_time():
    for t in trade_prospects(reader_of(near_and_far()), T0, SHIP):
        assert t.cycle_seconds == t.leg_seconds + t.return_seconds == t.trip_seconds
        assert t.credits_per_trip == t.leg_profit - t.return_cost
        assert t.credits_per_hour == round(t.credits_per_trip * 3600 / t.cycle_seconds, 1)


def test_the_return_jump_is_counted_in_cost_and_time():
    far = {t.plan.good: t for t in trade_prospects(reader_of(two_systems()), T0, SHIP, kind="inter")}
    copper = far["COPPER"]  # B1 (home) -> M1 (X1-NB): jump out, and the same jump back for the next round
    assert copper.plan.jump_costs == (0, 5_000) and copper.return_cost >= 5_000
    assert copper.return_seconds > 0 and copper.cycle_seconds == copper.leg_seconds + copper.return_seconds
    assert copper.credits_per_trip == copper.plan.profit - copper.return_cost
    assert (copper.buy_system, copper.sell_system) == (HOME, NB)


# The trip from a given ship to the buy market (reach), counted once before the repeating cycles.
def reach_server():
    """FOOD A1 -> B1 at home, next to SHIP-1 (at A1); GEMS F1 -> F2 pays more per hour but starts 300 away."""
    server = trade_world()
    server.add_waypoint(F1, 0, 300)
    server.add_waypoint(F2, 60, 300)
    server.add_good(F1, "GEMS", "EXPORT", price=20, volume=10)
    server.add_good(F2, "GEMS", "IMPORT", price=225, volume=10, sell=220)
    server.ships["SHIP-1"].speed = 10  # slower than the assumed ship (30)
    return server


def reader_of_ship():
    server = reach_server()
    cache = SqlFetchCache(StateStore.in_memory().engine)
    seed_gates(cache, server)
    cache_ship(cache, server, "SHIP-1")
    return cache.reader


def test_reach_is_the_ships_own_flight_to_the_buy_market_in_system():
    found = by_good(trade_prospects(reader_of_ship(), T0, SHIP, at_ship="SHIP-1"))
    food, gems = found["FOOD"], found["GEMS"]
    assert (food.reach_seconds, food.reach_cost) == (0, 0)  # the ship is at the buy market
    mode, d = gems.plan.modes[0], 300
    assert gems.reach_seconds == travel_seconds(d, 10, mode)  # SHIP-1's own speed
    assert gems.reach_cost == math.ceil(fuel_cost(d, mode, 400) * gems.plan.fuel_price / 100)
    total = gems.reach_seconds + gems.cycle_seconds
    assert gems.first_cycle_per_hour == round(gems.credits_per_trip * 3600 / total, 1)


def test_reach_counts_the_jump_to_a_buy_market_in_another_system():
    iron = by_good(trade_prospects(reader_of_ship(), T0, SHIP, kind="inter", at_ship="SHIP-1"))["IRON"]
    assert iron.buy_system == NB and iron.reach_cost >= 5_000  # M2 is across the gate: its ANTIMATTER, as in cycles
    assert iron.reach_seconds >= 600  # the jump's cooldown is time
    copper = by_good(trade_prospects(reader_of_ship(), T0, SHIP, kind="inter", at_ship="SHIP-1"))["COPPER"]
    assert copper.buy_system == HOME and copper.reach_cost < 5_000  # B1 is at home: no jump


def test_first_cycle_ranking_puts_a_far_better_route_below_a_near_one():
    reader = reader_of_ship()
    repeating = trade_prospects(reader, T0, SHIP, kind="intra", at_ship="SHIP-1")
    first = trade_prospects(reader, T0, SHIP, kind="intra", at_ship="SHIP-1", rank="first_cycle")
    assert [t.plan.good for t in repeating] == ["GEMS", "FOOD"]  # repeated, the far route earns more
    assert [t.plan.good for t in first] == ["FOOD", "GEMS"]  # but from here the near one is the better start


def test_without_a_ship_nothing_changes():
    plain = trade_prospects(reader_of_ship(), T0, SHIP)
    assert all((t.reach_seconds, t.reach_cost, t.first_cycle_per_hour) == (None, None, None) for t in plain)
    with_ship = trade_prospects(reader_of_ship(), T0, SHIP, at_ship="SHIP-1")
    assert [t.model_dump(exclude={"reach_seconds", "reach_cost", "first_cycle_per_hour"}) for t in with_ship] == [
        t.model_dump(exclude={"reach_seconds", "reach_cost", "first_cycle_per_hour"}) for t in plain]


def test_an_unknown_or_unplaced_ship_is_an_error():
    with pytest.raises(UnknownShip):
        trade_prospects(reader_of_ship(), T0, SHIP, at_ship="NOPE-1")
    server = reach_server()
    cache = SqlFetchCache(StateStore.in_memory().engine)  # no waypoints cached: SHIP-1's position has no coordinates
    cache_ship(cache, server, "SHIP-1")
    with pytest.raises(NoShipPosition):
        trade_prospects(cache.reader, T0, SHIP, at_ship="SHIP-1")
