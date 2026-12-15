"""Trade prospects rank a route by its repeating cycle: buy -> sell plus the way back (and the return jump)."""
from support.jump import HOME, NB, T0, seed_gates, two_systems
from support.prospects import trade_world

from actors.prospect import ShipSpec
from actors.prospect.opportunities import trade_prospects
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
