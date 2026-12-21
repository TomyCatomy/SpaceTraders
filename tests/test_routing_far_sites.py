"""Routing to a destination farther from fuel than the tank holds: FUEL kept in the hold, or a DRIFT reserve."""
from actors.routing import (
    DRIFT_RESERVE,
    escape_cargo,
    escape_fuel,
    plan_route,
    pour_units,
    poured,
    topped_up,
)

# Fuel only at S; B is 200 out, with waypoints every 60-70 on the way. Drone: tank 80, hold 15, speed 9.
FAR = {"S": (0, 0), "W1": (70, 0), "W2": (140, 0), "B": (200, 0)}


def path(route):
    return [(h.waypoint, h.mode, h.buy_fuel, h.cargo_refuel) for h in route.hops]


def test_pours_fill_a_small_tank_with_one_unit():
    assert pour_units(30, 80) == 1 and pour_units(80, 80) == 0
    assert pour_units(150, 400) == 2 and pour_units(350, 400) == 0
    assert poured(30, 1, 80) == 80 and poured(100, 2, 400) == 300
    assert topped_up(80) == 80 and topped_up(400) == 301


def test_escape_cargo_counts_the_units_poured_on_the_way_out():
    assert escape_fuel(FAR, "B", {"S"}, 80) == 200
    assert escape_cargo(FAR, "B", {"S"}, 80, 9, 15) == 2
    assert escape_cargo(FAR, "B", {"S"}, 80, 9, 1) is None  # one unit is not enough
    assert escape_cargo(FAR, "W1", {"S"}, 80, 9, 0) == 0  # the tank alone gets out


def test_far_site_is_reached_keeping_the_escape_fuel_in_the_hold():
    route = plan_route(FAR, "S", "B", 80, 80, 9, {"S"}, arrival_fuel=80, arrival_cargo=2, cargo_room=15)
    # Bought at S: the two pours on the way, the top-up on arrival and the two units kept.
    assert path(route) == [("S", "CRUISE", 5, 0), ("W1", "CRUISE", 0, 1), ("W2", "CRUISE", 0, 1),
                           ("B", "CRUISE", 0, 1)]
    assert route.arrival_fuel(80, 80) == 80 and route.cargo_fuel_left(0) == 2


def test_far_site_without_room_for_the_kept_fuel_has_no_route():
    assert plan_route(FAR, "S", "B", 80, 80, 9, {"S"}, arrival_fuel=80, arrival_cargo=2, cargo_room=4) is None


def test_far_site_with_a_drift_reserve_cruises_then_drifts():
    route = plan_route(FAR, "S", "B", 80, 80, 9, {"S"}, arrival_fuel=DRIFT_RESERVE, modes=("CRUISE", "DRIFT"))
    assert route.drifts >= 1 and route.arrival_fuel(80, 80) >= DRIFT_RESERVE
    assert route.seconds > 2000  # DRIFT is slow: the time shows in the plan


def test_kept_fuel_already_aboard_is_used_to_leave():
    route = plan_route(FAR, "B", "S", 80, 80, 9, {"S"}, cargo_fuel=2)
    assert path(route) == [("W2", "CRUISE", 0, 1), ("W1", "CRUISE", 0, 1), ("S", "CRUISE", 0, 0)]
