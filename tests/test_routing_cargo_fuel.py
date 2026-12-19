"""Routing with FUEL carried in the hold."""
import random

import pytest

from actors.routing import (
    FUEL_UNIT,
    PLANNED_MODES,
    distance,
    escape_fuel,
    fuel_cost,
    plan_route,
)

# A line of waypoints 300 apart; only A (the start) and T (a detour near W2) sell fuel. Tank 400.
LINE = {"A": (0, 0), "W1": (300, 0), "W2": (600, 0), "D": (900, 0), "T": (600, 120)}


LINE_STATIONS = {"A", "T"}


def cargo_path(route):
    return [(h.waypoint, h.refuel, h.buy_fuel, h.cargo_refuel) for h in route.hops]


def replay(coords, route, start, fuel, capacity, stations, cargo=0, room=0):
    """Fly the route, checking every hop fits the tank and every cargo action is possible; (tank, hold) at the end."""
    here, tank, hold = start, fuel, cargo
    for hop in route.hops:
        if hop.waypoint != here:
            tank -= fuel_cost(distance(coords[here], coords[hop.waypoint]), hop.mode)
            assert tank >= 0
            here = hop.waypoint
        if hop.refuel:
            assert here in stations
            tank = capacity
        if hop.buy_fuel:
            assert here in stations and hold + hop.buy_fuel <= cargo + room
            hold += hop.buy_fuel
        if hop.cargo_refuel:
            assert here not in stations and hop.cargo_refuel <= hold
            hold -= hop.cargo_refuel
            tank += hop.cargo_refuel * FUEL_UNIT
            assert tank <= capacity or capacity < FUEL_UNIT  # a small tank takes one unit and is filled
            tank = min(tank, capacity)
    assert here == route.hops[-1].waypoint
    return tank, hold


def test_cargo_fuel_full_fit_flies_straight_and_arrives_full():
    route = plan_route(LINE, "A", "D", 400, 400, 30, LINE_STATIONS, cargo_room=20)
    # Bought at A: what the pours on the way take, plus the top-up on arrival; nothing left in the hold.
    assert cargo_path(route) == [("A", False, 9, 0), ("W1", False, 0, 2), ("W2", False, 0, 3), ("D", False, 0, 4)]
    assert replay(LINE, route, "A", 400, 400, LINE_STATIONS, room=20) == (400, 0)
    assert route.fuel_bought == 9 and route.cargo_fuel_left(0) == 0


def test_cargo_fuel_partial_fit_still_uses_a_station():
    route = plan_route(LINE, "A", "D", 400, 400, 30, LINE_STATIONS, cargo_room=3)
    assert cargo_path(route) == [("A", False, 3, 0), ("W1", False, 0, 3), ("T", True, 0, 0), ("D", False, 0, 0)]
    assert replay(LINE, route, "A", 400, 400, LINE_STATIONS, room=3) == (400 - 323, 0)


def test_cargo_fuel_no_room_no_route():
    assert plan_route(LINE, "A", "D", 400, 400, 30, LINE_STATIONS, cargo_room=0) is None


def test_cargo_fuel_is_not_bought_when_the_route_does_not_need_it():
    route = plan_route(LINE, "A", "W1", 400, 400, 30, LINE_STATIONS, cargo_room=20)
    assert cargo_path(route) == [("W1", False, 0, 0)]


def test_fuel_already_in_the_hold_is_used_and_topped_up_on_arrival():
    route = plan_route(LINE, "W1", "W2", 50, 400, 30, LINE_STATIONS, cargo_fuel=3, cargo_room=0)
    assert cargo_path(route) == [("W1", False, 0, 3), ("W2", False, 0, 0)]
    assert replay(LINE, route, "W1", 50, 400, LINE_STATIONS, cargo=3) == (50, 0)
    route = plan_route(LINE, "W1", "W2", 350, 400, 30, LINE_STATIONS, cargo_fuel=3, cargo_room=0)
    assert cargo_path(route) == [("W2", False, 0, 3)]  # flies on the tank, tops up from the hold


def test_cargo_fuel_keeps_the_escape_reserve():
    # D is 300 from W2 and 323 from T, its nearest fuel: arriving with the reserve needs a top-up from the hold.
    route = plan_route(LINE, "A", "D", 400, 400, 30, LINE_STATIONS, arrival_fuel=323, cargo_room=20)
    assert replay(LINE, route, "A", 400, 400, LINE_STATIONS, room=20)[0] >= 323


def test_small_tanks_pour_one_unit_to_fill_up():
    coords = {"A": (0, 0), "W": (60, 0), "D": (120, 0)}
    route = plan_route(coords, "A", "D", 80, 80, 30, {"A"}, cargo_room=20)
    assert cargo_path(route) == [("A", False, 2, 0), ("W", False, 0, 1), ("D", False, 0, 1)]
    assert replay(coords, route, "A", 80, 80, {"A"}, room=20) == (80, 0)
    assert route.arrival_fuel(80, 80) == 80


@pytest.mark.parametrize("seed", range(40))
def test_cargo_fuel_is_never_slower_and_always_feasible(seed):
    rng = random.Random(2000 + seed)
    names = ["A", "B", "C", "D", "E"]
    coords = {n: (rng.randint(0, 900), rng.randint(0, 900)) for n in names}
    stations = {n for n in names if rng.random() < 0.4}
    capacity = rng.choice([200, 300, 400])
    fuel, cargo, room = rng.randint(0, capacity), rng.choice([0, 0, 2]), rng.choice([0, 3, 10, 40])
    start, dest = rng.sample(names, 2)
    reserve = rng.choice([0, escape_fuel(coords, dest, stations, capacity)])
    common = dict(fuel_stations=stations, arrival_fuel=reserve, modes=PLANNED_MODES)
    without = plan_route(coords, start, dest, fuel, capacity, 30, **common)
    route = plan_route(coords, start, dest, fuel, capacity, 30, **common, cargo_fuel=cargo, cargo_room=room)
    if without is not None:
        assert route is not None
        drift = lambda r: sum(h.seconds for h in r.hops if h.mode == "DRIFT")  # noqa: E731
        assert (drift(route), route.seconds) <= (drift(without), without.seconds)
    if route is None:
        return
    tank, _ = replay(coords, route, start, fuel, capacity, stations, cargo=cargo, room=room)
    assert tank >= reserve
    if route.fuel_bought:
        assert route.cargo_fuel_left(cargo) <= cargo  # what it bought is used up
