import random

import pytest

from actors.routing import (
    FUEL_UNIT,
    PLANNED_MODES,
    Hop,
    distance,
    escape_fuel,
    fuel_cost,
    plan_route,
    round_half_up,
    travel_seconds,
)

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


# --- escape reserve and DRIFT ------------------------------------------------------------------------------------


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
    route = plan_route(coords, "A", "D", 70, 400, 30, {"S"}, modes=PLANNED_MODES)
    assert [(h.waypoint, h.refuel, h.mode) for h in route.hops] == [
        ("W", False, "CRUISE"), ("S", True, "DRIFT"), ("D", False, "CRUISE")]
    assert route.drifts == 1


def test_no_fuel_at_all_cannot_even_drift():
    assert plan_route({"A": (0, 0), "D": (80, 0)}, "A", "D", 0, 100, 30, modes=PLANNED_MODES) is None


def test_unknown_modes_are_refused():
    with pytest.raises(ValueError):
        plan_route({"A": (0, 0), "D": (1, 0)}, "A", "D", 10, 10, 30, modes=("BURN",))


def brute_force_modes(coords, start, dest, fuel, capacity, speed, stations, arrival, max_hops=5):
    """Smallest (drift seconds, seconds, refuels, hops) with CRUISE and DRIFT hops and an arrival reserve."""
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
            for mode in PLANNED_MODES:
                spend, secs = fuel_cost(d, mode), travel_seconds(d, speed, mode)
                for departing_with, refuel in choices:
                    if spend <= departing_with:
                        walk(there, departing_with - spend, (cost[0] + (secs if mode == "DRIFT" else 0),
                                                             cost[1] + secs, cost[2] + refuel, cost[3] + 1), hops + 1)

    walk(start, fuel, (0, 0, 0, 0), 0)
    return best


@pytest.mark.parametrize("seed", range(30))
def test_modes_and_reserve_match_brute_force(seed):
    rng = random.Random(1000 + seed)
    names = ["A", "B", "C", "D"]
    coords = {n: (rng.randint(0, 150), rng.randint(0, 150)) for n in names}
    stations = {n for n in names if rng.random() < 0.4}
    capacity = rng.choice([40, 60, 90])
    fuel = rng.randint(0, capacity)
    start, dest = rng.sample(names, 2)
    arrival = rng.choice([0, rng.randint(0, capacity)])
    expected = brute_force_modes(coords, start, dest, fuel, capacity, 10, stations, arrival)
    route = plan_route(coords, start, dest, fuel, capacity, 10, stations, arrival_fuel=arrival, modes=PLANNED_MODES)
    if expected is None:
        assert route is None
        return
    drift = sum(h.seconds for h in route.hops if h.mode == "DRIFT")
    hops = len([h for h in route.hops if h.waypoint != start or h.fuel])
    assert (drift, route.seconds, route.refuels, hops) == expected
    assert route.arrival_fuel(fuel, capacity) >= arrival


# --- cargo fuel --------------------------------------------------------------------------------------------------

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
            assert tank <= capacity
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


def test_small_tanks_do_not_use_cargo_fuel():
    coords = {"A": (0, 0), "W": (60, 0), "D": (120, 0)}
    assert plan_route(coords, "A", "D", 80, 80, 30, {"A"}, cargo_room=20) is None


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
