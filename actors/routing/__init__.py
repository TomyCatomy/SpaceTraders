"""
Pure travel math and route planning inside one system. No I/O; used by TravelTo and by the test FakeServer.

Formulas: the navigation formulas published for SpaceTraders v2 by its docs and community guides (the OpenAPI spec
does not state them). `d` is the Euclidean distance between the two waypoints; `round` rounds half up, like the
server's JavaScript `Math.round`:

    fuel    CRUISE / STEALTH: max(1, round(d))   DRIFT: 1   BURN: max(2, 2 * round(d))
    seconds round(round(max(1, d)) * multiplier / speed + 15)
            multiplier: CRUISE 25, DRIFT 250, BURN 12.5, STEALTH 30

A ship with fuel capacity 0 (probes, satellites) spends no fuel. Two waypoints at the same coordinates (a planet
and its moon) are distance 0 apart and still cost 1 fuel. CRUISE (fuel and time) and DRIFT (time) matched live
navigate responses exactly; BURN is planned with but unverified against the live API until the first live BURN
flight (it is the published formula); STEALTH is unchecked and not planned with.

Planning (`plan_route`) is Dijkstra over states (waypoint, fuel in the tank, FUEL units in the cargo hold, FUEL
bought yet). From a state, the ship may fly to any other waypoint in any allowed flight mode (`modes`, a subset of
PLANNED_MODES: CRUISE, BURN, DRIFT; the caller opts in to BURN and DRIFT) whose fuel cost fits the fuel it departs
with: the fuel it has; a full tank if the waypoint
sells fuel (it refuels there first); or, where fuel is not sold, the fuel it has plus whole FUEL units moved from the
hold. At the first fuel station it stops at, it fills the hold with FUEL (cut afterwards to what the route uses).
Refuelling and buying take no game time. The cost is lexicographic (DRIFT seconds, seconds, refuels, refuels from
cargo, hops):
- DRIFT seconds first, so a route without DRIFT wins whenever one exists (it has 0), and otherwise the route drifts as
  little as it can (a stranded ship cruises as far as its fuel goes, then drifts the rest to fuel, and cruises on);
- then total flight time; of two equally fast routes the one with fewer refuels, then fewer of them from cargo
  (less FUEL bought), then fewer hops, wins.
Fuel itself is not in the cost: with BURN allowed the planner takes the fastest feasible mix, burning wherever the
tank allows, and adds refuel stops (or burns only part of the way, or cruises) where a BURN hop does not fit (at 2
fuel per unit of distance, a 400 tank covers 200 units per BURN hop). Profit is time-bound and fuel is a small part
of it, so callers that allow BURN want exactly that.
Remaining ties are broken deterministically (waypoints are expanded in symbol order, modes in PLANNED_MODES order:
CRUISE, BURN, DRIFT), whatever the order of the input. Without a fuel constraint (`ignore_fuel`) BURN is never slower
than CRUISE and DRIFT only slower, so the plan burns if allowed; a tankless ship (fuel capacity 0) always cruises,
since whether the game lets one BURN is unchecked.

A state is accepting when it is at the destination with at least `arrival_fuel` left (the escape reserve, see
`escape_fuel`): the search runs on through states at the destination with less, so the plan may refuel earlier, or
top up, to arrive with the reserve; FUEL left in the hold counts for the reserve as far as it fits whole into the
tank on arrival. A popped state is skipped when the same waypoint was popped before with at least as much fuel in the
tank and in the hold (and FUEL not bought yet if this one has not): that earlier label is no worse in cost and in
resources (and acceptance only asks for more fuel), so it dominates. A label does not record the mode it arrived in
(the next hop's options and costs do not depend on it), so this stays exact with any set of modes. This keeps the
search small while staying exact. Worst case seen on an 80-waypoint system with a 400 tank and a 40-unit hold: about
2 s of CPU per plan. BURN makes more distinct tank levels reachable: in a synthetic benchmark (80 random waypoints, a
quarter or a tenth of them selling fuel, 400 tank, 40-unit hold) the worst plan took 1.5 s with CRUISE, BURN and
DRIFT against 0.7 s with CRUISE and DRIFT (mean 0.25-0.5 s against 0.06-0.13 s).
"""
from actors.routing.formulas import FUEL_UNIT, PLANNED_MODES, distance, fuel_cost, round_half_up, travel_seconds
from actors.routing.planner import plan_route
from actors.routing.route import Hop, Route, escape_fuel

__all__ = [
    "FUEL_UNIT", "Hop", "PLANNED_MODES", "Route", "distance", "escape_fuel", "fuel_cost", "plan_route",
    "round_half_up", "travel_seconds",
]
