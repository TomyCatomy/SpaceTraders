"""Routing with an escape reserve, drift and burn, checked against brute force."""
import random

import pytest
from support.routing import path, plan

from actors.routing import (
    PLANNED_MODES,
    Hop,
    distance,
    escape_fuel,
    fuel_cost,
    plan_route,
    travel_seconds,
)

CRUISE_DRIFT = ("CRUISE", "DRIFT")


def test_escape_fuel():
    coords = {"A": (0, 0), "S": (30, 0), "T": (0, 50), "D": (60, 0)}
    assert escape_fuel(coords, "D", {"S", "T"}, 100) == 30
    assert escape_fuel(coords, "S", {"S", "T"}, 100) == 0  # sells fuel itself
    assert escape_fuel(coords, "D", (), 100) == 0  # nothing to escape to
    assert escape_fuel(coords, "D", {"S"}, 0) == 0  # probes


def test_escape_reserve_forces_an_earlier_refuel():
    # A -> D direct (70) leaves 30, short of the 32 needed from D to the nearest fuel (S): top up at S on the way.
    coords = {"A": (0, 0), "S": (60, 30), "D": (70, 0)}
    assert path(plan(coords, stations={"S"})) == [("D", False)]  # without the reserve: stranded with 30
    route = plan_route(coords, "A", "D", 100, 100, 30, {"S"}, arrival_fuel=32)
    assert path(route) == [("S", True), ("D", False)] and route.arrival_fuel(100, 100) == 68


def test_escape_reserve_tops_up_at_the_start():
    coords = {"A": (0, 0), "D": (60, 0)}
    assert path(plan_route(coords, "A", "D", 80, 100, 30, {"A"}, arrival_fuel=40)) == [("A", True), ("D", False)]


def test_escape_reserve_that_cannot_be_kept_has_no_route():
    coords = {"A": (0, 0), "S": (0, 0), "D": (90, 0)}
    assert plan_route(coords, "A", "D", 100, 100, 30, {"S"}, arrival_fuel=90) is None
    route = plan_route(coords, "A", "D", 100, 100, 30, {"S"}, arrival_fuel=90, modes=PLANNED_MODES)
    assert [(h.waypoint, h.mode) for h in route.hops] == [("D", "DRIFT")]  # 1 fuel: arrives with 99


def test_already_there_needs_no_reserve():
    assert plan_route({"A": (0, 0)}, "A", "A", 5, 100, 30, (), arrival_fuel=50).hops == []


def test_drift_only_when_no_cruise_route_exists():
    coords = {"A": (0, 0), "D": (80, 0)}
    route = plan_route(coords, "A", "D", 100, 100, 30, modes=PLANNED_MODES)
    assert [h.mode for h in route.hops] == ["CRUISE"]
    route = plan_route(coords, "A", "D", 50, 100, 30, modes=PLANNED_MODES)
    assert route.hops == [Hop(waypoint="D", fuel=1, seconds=travel_seconds(80, 30, "DRIFT"), mode="DRIFT")]
    assert plan_route(coords, "A", "D", 50, 100, 30) is None  # CRUISE only


def test_stranded_ship_cruises_as_far_as_it_can_then_drifts_to_fuel_and_cruises_on():
    # 70 fuel; the only fuel (S) is 270 away. W is on the way, 60 out. D is beyond S.
    coords = {"A": (0, 0), "W": (60, 0), "S": (270, 0), "D": (350, 0)}
    route = plan_route(coords, "A", "D", 70, 400, 30, {"S"}, modes=CRUISE_DRIFT)
    assert [(h.waypoint, h.refuel, h.mode) for h in route.hops] == [
        ("W", False, "CRUISE"), ("S", True, "DRIFT"), ("D", False, "CRUISE")]
    assert route.drifts == 1


def test_no_fuel_at_all_cannot_even_drift():
    assert plan_route({"A": (0, 0), "D": (80, 0)}, "A", "D", 0, 100, 30, modes=PLANNED_MODES) is None


def test_unknown_modes_are_refused():
    with pytest.raises(ValueError):
        plan_route({"A": (0, 0), "D": (1, 0)}, "A", "D", 10, 10, 30, modes=("STEALTH",))


def brute_force_modes(coords, start, dest, fuel, capacity, speed, stations, arrival, modes, max_hops=5):
    """Smallest (drift seconds, seconds, refuels, hops) with hops in `modes` and an arrival reserve."""
    best = None
    nodes = sorted(coords)

    def walk(here, tank, cost, hops):
        nonlocal best
        if here == dest and tank >= arrival:
            best = cost if best is None or cost < best else best
            return
        if hops == max_hops:
            return
        choices = [(tank, 0)] + ([(capacity, 1)] if here in stations and tank < capacity else [])
        for there in nodes:
            if there == here:
                continue
            d = distance(coords[here], coords[there])
            for mode in modes:
                spend, secs = fuel_cost(d, mode), travel_seconds(d, speed, mode)
                for departing_with, refuel in choices:
                    if spend <= departing_with:
                        walk(there, departing_with - spend, (cost[0] + (secs if mode == "DRIFT" else 0),
                                                             cost[1] + secs, cost[2] + refuel, cost[3] + 1), hops + 1)

    walk(start, fuel, (0, 0, 0, 0), 0)
    return best


@pytest.mark.parametrize("modes", [CRUISE_DRIFT, PLANNED_MODES])
@pytest.mark.parametrize("seed", range(30))
def test_modes_and_reserve_match_brute_force(seed, modes):
    rng = random.Random(1000 + seed)
    names = ["A", "B", "C", "D"]
    coords = {n: (rng.randint(0, 150), rng.randint(0, 150)) for n in names}
    stations = {n for n in names if rng.random() < 0.4}
    capacity = rng.choice([40, 60, 90])
    fuel = rng.randint(0, capacity)
    start, dest = rng.sample(names, 2)
    arrival = rng.choice([0, rng.randint(0, capacity)])
    expected = brute_force_modes(coords, start, dest, fuel, capacity, 10, stations, arrival, modes)
    route = plan_route(coords, start, dest, fuel, capacity, 10, stations, arrival_fuel=arrival, modes=modes)
    if expected is None:
        assert route is None
        return
    drift = sum(h.seconds for h in route.hops if h.mode == "DRIFT")
    hops = len([h for h in route.hops if h.waypoint != start or h.fuel])
    assert (drift, route.seconds, route.refuels, hops) == expected
    assert route.arrival_fuel(fuel, capacity) >= arrival
