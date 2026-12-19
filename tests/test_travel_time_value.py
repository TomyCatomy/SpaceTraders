"""TravelTo with a value of time: BURN only where it pays, the fuel price it assumes, and crash safety."""
from datetime import datetime, timezone
from types import SimpleNamespace

from support.travel import travel, world

from actors.routing import DEFAULT_FUEL_PRICE
from actors.travel.plan import _price_fuel
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore

# A1 -> D4 is 140 at speed 30: BURN saves 59 s for 140 more fuel (1.4 FUEL units), so it pays above 2.37 credits/s at
# the default fuel price.


def big_tank():
    return world(fuel=400, capacity=400)


def small_tank():
    return world(fuel=200, capacity=200)


async def trip_modes(server, **kwargs):
    final, _ = await run_actor(server, StateStore.in_memory(), travel(allow_burn=True, **kwargs))
    assert final.status is Status.DONE, final.last_error
    return final, [(h.waypoint, h.mode) for h in final.hops]


async def test_low_time_value_cruises_even_with_burn_allowed():
    server = big_tank()
    final, modes = await trip_modes(server, time_value=1.0)
    assert modes == [("X1-TEST-D4", "CRUISE")]
    assert final.fuel_price == DEFAULT_FUEL_PRICE  # none given, none cached
    assert server.flights == [("SHIP-1", "X1-TEST-D4", "CRUISE", 140)]


async def test_high_time_value_burns():
    server = big_tank()
    _, modes = await trip_modes(server, time_value=10.0)
    assert modes == [("X1-TEST-D4", "BURN")]
    assert server.flights == [("SHIP-1", "X1-TEST-D4", "BURN", 280)]


async def test_a_cheap_fuel_price_tips_it_to_burn():
    _, modes = await trip_modes(big_tank(), time_value=2.0)
    assert modes == [("X1-TEST-D4", "CRUISE")]  # 118 credits of time < 140 of fuel
    _, modes = await trip_modes(big_tank(), time_value=2.0, fuel_price=50)
    assert modes == [("X1-TEST-D4", "BURN")]  # 118 > 70


async def test_without_a_time_value_the_fastest_trip_is_taken():
    final, modes = await trip_modes(big_tank())
    assert modes == [("X1-TEST-D4", "BURN")] and final.fuel_price is None


def test_fuel_price_comes_from_the_cache():
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    prices = [SimpleNamespace(listing="IMPORT", purchase_price=40, at=at),
              SimpleNamespace(listing="EXCHANGE", purchase_price=73, at=at)]
    reader = SimpleNamespace(cheapest=lambda good, system: prices if (good, system) == ("FUEL", "X1-TEST") else [])
    s = travel(time_value=1.0, system="X1-TEST")
    _price_fuel(s, SimpleNamespace(cache=SimpleNamespace(reader=reader)))
    assert s.fuel_price == 73  # imports are not sold to us
    given = travel(time_value=1.0, system="X1-TEST", fuel_price=90)
    _price_fuel(given, SimpleNamespace(cache=SimpleNamespace(reader=reader)))
    assert given.fuel_price == 90


async def test_time_valued_trip_is_crash_safe():
    await assert_crash_safe(big_tank, lambda: travel(allow_burn=True, time_value=1.0))


async def test_time_valued_trip_with_fuel_stops_is_crash_safe():
    report = await assert_crash_safe(small_tank, lambda: travel(allow_burn=True, time_value=10.0))
    assert report.reference_calls >= 5
