import random

import pytest

from actors.routing import Hop, distance, fuel_cost, plan_route, round_half_up, travel_seconds

# --- formulas ----------------------------------------------------------------------------------------------------


def test_fuel_cost_cruise():
    assert fuel_cost(0) == 1  # a moon at its planet's coordinates still costs 1
    assert fuel_cost(0.4) == 1
    assert fuel_cost(2.5) == 3  # half up, like the server's Math.round (Python's round(2.5) is 2)
    assert fuel_cost(50) == 50
    assert fuel_cost(50, fuel_capacity=0) == 0  # probes spend no fuel


def test_fuel_cost_other_modes():
    assert fuel_cost(80, "DRIFT") == 1
    assert fuel_cost(80, "BURN") == 160
    assert fuel_cost(0.2, "BURN") == 2


def test_travel_seconds():
    assert travel_seconds(50, 30) == 57  # round(50 * 25 / 30 + 15) = round(56.67)
    assert travel_seconds(0, 30) == 16  # distance counts as at least 1
    assert travel_seconds(1, 2) == 28  # 12.5 + 15 = 27.5, rounded half up
    assert travel_seconds(10, 10, "DRIFT") == 265


def test_round_half_up():
    assert [round_half_up(x) for x in (0.5, 1.5, 2.5, -0.5, 2.49)] == [1, 2, 3, 0, 2]


# --- planning on handcrafted graphs ------------------------------------------------------------------------------


def plan(coords, start="A", dest="D", fuel=100, capacity=100, speed=30, stations=()):
    return plan_route(coords, start, dest, fuel, capacity, speed, stations)


def path(route):
    return [(h.waypoint, h.refuel) for h in route.hops]


def test_direct_hop_is_optimal_when_in_range():
    coords = {"A": (0, 0), "M": (40, 1), "D": (80, 0)}
    route = plan(coords, stations={"A", "M", "D"})
    assert path(route) == [("D", False)]
    assert route.hops[0] == Hop(waypoint="D", fuel=80, seconds=travel_seconds(80, 30))


def test_refuel_detour_when_the_tank_is_too_small():
    coords = {"A": (0, 0), "S": (60, 30), "N": (70, 0), "D": (140, 0)}
    route = plan(coords, stations={"S"})
    # N is on the straight line but sells no fuel; S is a detour that does.
    assert path(route) == [("S", True), ("D", False)]
    assert route.refuels == 1
    assert route.seconds == travel_seconds(distance((0, 0), (60, 30)), 30) + travel_seconds(
        distance((60, 30), (140, 0)), 30)


def test_refuels_where_the_ship_is_when_needed():
    coords = {"A": (0, 0), "D": (90, 0)}
    assert path(plan(coords, fuel=20, stations={"A"})) == [("A", True), ("D", False)]


def test_unreachable():
    coords = {"A": (0, 0), "S": (90, 0), "D": (200, 0)}
    assert plan(coords, stations={"A", "S"}) is None  # S -> D is 110 > a 100 tank
    assert plan(coords, dest="NOWHERE") is None


def test_probe_has_no_fuel_constraint():
    coords = {"A": (0, 0), "S": (90, 0), "D": (5000, 0)}
    route = plan(coords, fuel=0, capacity=0)
    assert path(route) == [("D", False)] and route.fuel == 0


def test_zero_distance_hop_costs_one_fuel():
    coords = {"A": (10, 10), "D": (10, 10)}
    assert plan(coords, fuel=1).hops == [Hop(waypoint="D", fuel=1, seconds=16)]
    assert plan(coords, fuel=0) is None


def test_start_is_destination():
    assert plan({"A": (0, 0)}, dest="A").hops == []


def test_ties_prefer_fewer_refuels_then_symbol_order():
    # Two mirror-image detours, equally fast; the tank suffices without refuelling.
    coords = {"A": (0, 0), "P": (50, 10), "Q": (50, -10), "D": (100, 0), "X": (50, 200)}
    blocked = {"A": (0, 0), "P": (50, 10), "Q": (50, -10), "D": (100, 0)}
    route = plan(blocked, fuel=150, capacity=150, stations={"P", "Q"})
    assert path(route) == [("D", False)]
    # Force a stop: tank 60 cannot do the 100 direct hop; P and Q are equivalent, so the alphabetical one wins,
    # and the plan refuels only once.
    route = plan(coords, fuel=60, capacity=60, stations={"Q", "P"})
    assert path(route) == [("P", True), ("D", False)]
    shuffled = dict(reversed(list(coords.items())))
    assert path(plan(shuffled, fuel=60, capacity=60, stations=["Q", "P"])) == path(route)


def test_equal_time_without_refuel_beats_with_refuel():
    # Through S (a station) or T (not one) is equally fast; fuel suffices either way, so no refuel is planned.
    coords = {"A": (0, 0), "S": (50, 30), "T": (50, -30), "D": (100, 0)}
    route = plan(coords, fuel=150, capacity=150, stations={"S", "A"}, speed=1)
    assert route.refuels == 0


# --- against brute force on random small systems -----------------------------------------------------------------


def brute_force(coords, start, dest, fuel, capacity, speed, stations, max_hops=6):
    """Smallest (seconds, refuels, hops) over every hop sequence of up to `max_hops` hops and refuel choice."""
    best = None
    nodes = sorted(coords)

    def walk(here, tank, cost, hops):
        nonlocal best
        if here == dest:
            best = cost if best is None or cost < best else best
            return
        if hops == max_hops:
            return
        choices = [(tank, 0)] + ([(capacity, 1)] if here in stations and tank < capacity else [])
        for there in nodes:
            if there == here:
                continue
            d = distance(coords[here], coords[there])
            for departing_with, refuel in choices:
                if fuel_cost(d) <= departing_with:
                    walk(there, departing_with - fuel_cost(d),
                         (cost[0] + travel_seconds(d, speed), cost[1] + refuel, cost[2] + 1), hops + 1)

    walk(start, fuel, (0, 0, 0), 0)
    return best


@pytest.mark.parametrize("seed", range(40))
def test_matches_brute_force(seed):
    rng = random.Random(seed)
    names = ["A", "B", "C", "D", "E"]
    coords = {n: (rng.randint(0, 120), rng.randint(0, 120)) for n in names}
    stations = {n for n in names if rng.random() < 0.4}
    capacity = rng.choice([40, 60, 90])
    fuel = rng.randint(0, capacity)
    start, dest = rng.sample(names, 2)
    speed = rng.choice([2, 10, 30])
    expected = brute_force(coords, start, dest, fuel, capacity, speed, stations)
    route = plan_route(coords, start, dest, fuel, capacity, speed, stations)
    if expected is None:
        assert route is None
        return
    assert (route.seconds, route.refuels, len([h for h in route.hops if h.waypoint != start or h.fuel])) == expected
    # The route is feasible as flown: replay it.
    tank, here = fuel, start
    for hop in route.hops:
        if hop.waypoint != here:
            tank -= fuel_cost(distance(coords[here], coords[hop.waypoint]))
            assert tank >= 0
            here = hop.waypoint
        if hop.refuel:
            assert here in stations
            tank = capacity
    assert here == dest


def test_brute_force_helper_sanity():
    assert brute_force({"A": (0, 0), "D": (3, 4)}, "A", "D", 10, 10, 30, set()) == (travel_seconds(5, 30), 0, 1)
