"""Routing by credits: a value of time against the fuel burned, checked against brute force."""
import random

import pytest
from support.routing import brute_force_modes

from actors.routing import PLANNED_MODES, CostModel, plan_route, travel_seconds

ALL = PLANNED_MODES  # CRUISE, BURN, DRIFT
STRAIGHT = {"A": (0, 0), "D": (80, 0)}  # BURN saves 34 s at speed 30 for 80 more fuel (80 credits): pays above 2.35/s
VIA_S = {"A": (0, 0), "S": (150, 0), "D": (300, 0)}  # BURN needs a refuel stop at S; pays above 2.75/s


def modes_of(route):
    return [(h.waypoint, h.refuel, h.mode) for h in route.hops]


def valued(coords, time_value, fuel=400, stations=(), fuel_price=None, **kw):
    return plan_route(coords, "A", "D", fuel, 400, 30, stations, modes=ALL, time_value=time_value,
                      fuel_price=fuel_price, **kw)


def test_burn_only_when_the_time_saved_is_worth_its_fuel():
    assert (travel_seconds(80, 30, "CRUISE"), travel_seconds(80, 30, "BURN")) == (82, 48)
    assert modes_of(valued(STRAIGHT, 1.0)) == [("D", False, "CRUISE")]
    assert modes_of(valued(STRAIGHT, 5.0)) == [("D", False, "BURN")]
    assert modes_of(valued(STRAIGHT, 0.0)) == [("D", False, "CRUISE")]  # no value of time: the least fuel


def test_fuel_price_moves_the_break_even():
    assert modes_of(valued(STRAIGHT, 2.0)) == [("D", False, "CRUISE")]  # 68 credits of time < 80 of fuel
    assert modes_of(valued(STRAIGHT, 2.0, fuel_price=73)) == [("D", False, "BURN")]  # 68 > 58.4


def test_burn_with_an_extra_refuel_stop_loses_at_a_moderate_time_value():
    # CRUISE direct: 265 s, 300 fuel. BURN via S (refuel there): 156 s, 600 fuel. BURN then CRUISE: 218 s, 450 fuel.
    assert modes_of(valued(VIA_S, 2.0, stations={"S"})) == [("D", False, "CRUISE")]
    assert modes_of(valued(VIA_S, 5.0, stations={"S"})) == [("S", True, "BURN"), ("D", False, "BURN")]
    assert modes_of(valued(VIA_S, None, stations={"S"})) == [("S", True, "BURN"), ("D", False, "BURN")]  # by time


def test_drift_stays_the_last_resort_with_a_time_value():
    assert modes_of(valued(STRAIGHT, 0.0, fuel=100)) == [("D", False, "CRUISE")]
    assert modes_of(valued(STRAIGHT, 5.0, fuel=50)) == [("D", False, "DRIFT")]


def test_ignoring_fuel_still_prices_the_fuel():
    assert modes_of(valued(STRAIGHT, 1.0, fuel=0, ignore_fuel=True)) == [("D", False, "CRUISE")]
    assert modes_of(valued(STRAIGHT, 5.0, fuel=0, ignore_fuel=True)) == [("D", False, "BURN")]


def test_without_a_time_value_the_plan_is_unchanged():
    rng = random.Random(7)
    coords = {f"W{i}": (rng.randint(0, 400), rng.randint(0, 400)) for i in range(10)}
    stations = {w for w in coords if rng.random() < 0.3}
    for dest in sorted(coords)[1:]:
        common = dict(fuel_stations=stations, modes=ALL, cargo_room=10)
        assert plan_route(coords, "W0", dest, 200, 300, 30, **common, time_value=None, fuel_price=50) == \
            plan_route(coords, "W0", dest, 200, 300, 30, **common)


def test_negative_values_are_refused():
    with pytest.raises(ValueError):
        valued(STRAIGHT, -1.0)


@pytest.mark.parametrize("time_value", [0.0, 0.5, 2.5, 20.0])
@pytest.mark.parametrize("seed", range(25))
def test_valued_routes_match_brute_force(seed, time_value):
    rng = random.Random(2000 + seed)
    names = ["A", "B", "C", "D"]
    coords = {n: (rng.randint(0, 150), rng.randint(0, 150)) for n in names}
    stations = {n for n in names if rng.random() < 0.4}
    capacity, speed, price = rng.choice([40, 60, 90]), rng.choice([10, 30]), rng.choice([50, 100])
    fuel = rng.randint(0, capacity)
    start, dest = rng.sample(names, 2)
    arrival = rng.choice([0, rng.randint(0, capacity)])
    pricing = CostModel(time_value, price)
    expected = brute_force_modes(coords, start, dest, fuel, capacity, speed, stations, arrival, ALL, pricing=pricing)
    route = plan_route(coords, start, dest, fuel, capacity, speed, stations, arrival_fuel=arrival, modes=ALL,
                       time_value=time_value, fuel_price=price)
    if expected is None:
        assert route is None
        return
    drift = sum(h.seconds for h in route.hops if h.mode == "DRIFT")
    value = sum(pricing.value(h.seconds, h.fuel) for h in route.hops)
    hops = len([h for h in route.hops if h.waypoint != start or h.fuel])
    assert drift == expected[0] and value == pytest.approx(expected[1])
    assert (route.refuels, hops) == expected[2:]
    assert route.arrival_fuel(fuel, capacity) >= arrival
