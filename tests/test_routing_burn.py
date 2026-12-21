"""Routing with BURN hops: fastest when they fit, refuel stops or CRUISE when they do not, DRIFT still last."""
import random

from actors.routing import PLANNED_MODES, travel_seconds
from actors.routing import plan_route as route_of

ALL = PLANNED_MODES  # CRUISE, BURN, DRIFT


def modes_of(route):
    return [(h.waypoint, h.refuel, h.mode) for h in route.hops]


def test_burn_is_planned_in_order_and_opt_in():
    assert PLANNED_MODES == ("CRUISE", "BURN", "DRIFT")
    coords = {"A": (0, 0), "D": (80, 0)}
    assert modes_of(route_of(coords, "A", "D", 400, 400, 30)) == [("D", False, "CRUISE")]  # default: CRUISE only


def test_burn_is_chosen_when_it_fits():
    coords = {"A": (0, 0), "D": (80, 0)}
    route = route_of(coords, "A", "D", 400, 400, 30, modes=ALL)
    assert modes_of(route) == [("D", False, "BURN")]
    assert route.fuel == 160 and route.seconds == travel_seconds(80, 30, "BURN") < travel_seconds(80, 30, "CRUISE")


def test_burn_that_does_not_fit_falls_back_to_cruise():
    coords = {"A": (0, 0), "D": (300, 0)}  # BURN would take 600 of a 400 tank
    assert modes_of(route_of(coords, "A", "D", 400, 400, 30, modes=ALL)) == [("D", False, "CRUISE")]


def test_long_trip_burns_with_a_refuel_stop_when_that_is_faster():
    coords = {"A": (0, 0), "S": (150, 0), "D": (300, 0)}
    route = route_of(coords, "A", "D", 400, 400, 30, {"S"}, modes=ALL)
    assert modes_of(route) == [("S", True, "BURN"), ("D", False, "BURN")]
    assert route.seconds == 2 * travel_seconds(150, 30, "BURN") < travel_seconds(300, 30, "CRUISE")
    assert modes_of(route_of(coords, "A", "D", 400, 400, 30, {"S"})) == [("D", False, "CRUISE")]  # CRUISE only


def test_burns_part_of_the_way_when_the_tank_allows_no_more():
    # No fuel anywhere: burning A -> W (200 fuel) and cruising W -> D (200) is the fastest use of a 400 tank.
    coords = {"A": (0, 0), "W": (100, 0), "D": (300, 0)}
    route = route_of(coords, "A", "D", 400, 400, 30, modes=ALL)
    assert modes_of(route) == [("W", False, "BURN"), ("D", False, "CRUISE")]
    assert route.fuel == 400 and route.seconds < travel_seconds(300, 30, "CRUISE")


def test_drift_is_still_the_last_resort():
    coords = {"A": (0, 0), "D": (80, 0)}
    assert modes_of(route_of(coords, "A", "D", 100, 100, 30, modes=ALL)) == [("D", False, "CRUISE")]
    assert modes_of(route_of(coords, "A", "D", 50, 100, 30, modes=ALL)) == [("D", False, "DRIFT")]


def test_burn_keeps_the_arrival_reserve():
    # Burning straight to D (160) would leave 40, short of the 60 reserve: cruise (80) instead.
    coords = {"A": (0, 0), "D": (80, 0)}
    route = route_of(coords, "A", "D", 200, 200, 30, arrival_fuel=60, modes=ALL)
    assert modes_of(route) == [("D", False, "CRUISE")] and route.arrival_fuel(200, 200) == 120


def test_equal_time_prefers_cruise():
    # So fast that both modes take the 15 s floor: CRUISE, which spends less fuel, wins.
    coords = {"A": (0, 0), "D": (1, 0)}
    assert travel_seconds(1, 1000, "CRUISE") == travel_seconds(1, 1000, "BURN")
    assert modes_of(route_of(coords, "A", "D", 100, 100, 1000, modes=ALL)) == [("D", False, "CRUISE")]


def test_ignoring_fuel_burns_but_a_probe_cruises():
    coords = {"A": (0, 0), "D": (300, 0)}
    assert modes_of(route_of(coords, "A", "D", 0, 400, 30, ignore_fuel=True, modes=ALL)) == [("D", False, "BURN")]
    assert modes_of(route_of(coords, "A", "D", 0, 400, 30, ignore_fuel=True)) == [("D", False, "CRUISE")]
    probe = route_of(coords, "A", "D", 0, 0, 30, modes=ALL)  # whether a tankless ship may BURN is unchecked
    assert modes_of(probe) == [("D", False, "CRUISE")] and probe.fuel == 0


def test_plans_with_burn_are_deterministic_whatever_the_input_order():
    rng = random.Random(16)  # a system where the plan burns, with cargo fuel
    coords = {f"W{i}": (rng.randint(0, 600), rng.randint(0, 600)) for i in range(12)}
    stations = {w for w in coords if rng.random() < 0.3}
    common = dict(fuel=150, fuel_capacity=300, speed=30, cargo_room=10)
    reference = route_of(coords, "W0", "W1", fuel_stations=sorted(stations), modes=ALL, **common)
    assert "BURN" in {h.mode for h in reference.hops}
    for seed in range(5):
        names = list(coords)
        random.Random(seed).shuffle(names)
        again = route_of({n: coords[n] for n in names}, "W0", "W1", fuel_stations=sorted(stations, reverse=True),
                         modes=ALL[::-1], **common)
        assert again == reference
