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
navigate responses exactly, and so did BURN (fuel and time; X1-AN9, F53 -> D44, d 80.06, speed 36: 43 s and
160 fuel, as predicted); STEALTH is unchecked and not planned with.

Planning (`plan_route`) is Dijkstra over states (waypoint, fuel in the tank, FUEL units in the cargo hold, FUEL
bought yet). From a state, the ship may fly to any other waypoint in any allowed flight mode (`modes`, a subset of
PLANNED_MODES: CRUISE, BURN, DRIFT; the caller opts in to BURN and DRIFT) whose fuel cost fits the fuel it departs
with: the fuel it has; a full tank if the waypoint
sells fuel (it refuels there first); or, where fuel is not sold, the fuel it has plus whole FUEL units moved from the
hold. At the first fuel station it stops at, it fills the hold with FUEL (cut afterwards to what the route uses).
Refuelling and buying take no game time. The cost is lexicographic (DRIFT seconds, value, refuels, refuels from
cargo, hops), where `value` is the flight time by default, or, with a `time_value` (credits per second), credits:

    value = seconds * time_value + fuel burned (tank units) * fuel_price / FUEL_UNIT

(`CostModel`; `fuel_price` per market unit of FUEL, default DEFAULT_FUEL_PRICE). Only fuel burned counts: FUEL
bought into the tank or the hold and not burned stays aboard for later, and the purchase is cut to what the route
uses anyway.
- DRIFT seconds first, so a route without DRIFT wins whenever one exists (it has 0), and otherwise the route drifts as
  little as it can (a stranded ship cruises as far as its fuel goes, then drifts the rest to fuel, and cruises on).
  This holds with a time value too: DRIFT is ten times slower than CRUISE for 1 fuel, so by value it would win only
  below about 0.1 credits/s (well under any work worth a ship); keeping it a last resort also keeps the `ignore_fuel`
  shortcut exact (that plan never drifts, and refuels are free in the value, so it is a lower bound);
- then the value; of two equally good routes the one with fewer refuels, then fewer of them from cargo (less FUEL
  bought), then fewer hops, wins.
By time (no `time_value`), fuel is not in the cost: with BURN allowed the planner takes the fastest feasible mix,
burning wherever the tank allows, and adds refuel stops (or burns only part of the way, or cruises) where a BURN hop
does not fit (at 2 fuel per unit of distance, a 400 tank covers 200 units per BURN hop). With a time value, a BURN hop
of distance d saves about 12.5 * d / speed seconds for d more tank units, so it pays above about
fuel_price / FUEL_UNIT * speed / 12.5 credits/s: at 73 credits per FUEL unit, 0.9 credits/s (3,200/h) at speed 15,
2.1 credits/s (7,600/h) at speed 36. Extra refuel stops cost nothing in the value (refuelling takes no game time);
what they cost is the fuel the extra BURN hops burn, which the value counts. A time value of 0 minimises fuel.
Remaining ties are broken deterministically (waypoints are expanded in symbol order, modes in PLANNED_MODES order:
CRUISE, BURN, DRIFT), whatever the order of the input. Without a fuel constraint (`ignore_fuel`) BURN is never slower
than CRUISE and DRIFT only slower, so the plan burns if allowed (by time; with a time value, where it pays); a
tankless ship (fuel capacity 0) always cruises, since whether the game lets one BURN is unchecked.

A state is accepting when it is at the destination with at least `arrival_fuel` left (the escape reserve, see
`escape_fuel`): the search runs on through states at the destination with less, so the plan may refuel earlier, or
top up, to arrive with the reserve; FUEL left in the hold counts for the reserve as far as it fits into the tank on
arrival (`pour_units`: whole units, or one unit into a tank smaller than one). Where the escape needs more than the
tank, it is kept in the hold instead: `arrival_cargo` units (`escape_cargo`: the fewest units a least-fuel CRUISE
route from the destination to one of the nearest fuel stations pours, starting `topped_up`), on top of a topped-up
tank. Leaving in DRIFT needs only DRIFT_RESERVE (1) fuel.
A popped state is skipped when the same waypoint was popped before with at least as much fuel in the tank and in
the hold (and FUEL not bought yet if this one has not): that earlier label is no worse in cost and in resources
(and acceptance only asks for more fuel or FUEL), so it dominates. Exact with either cost: every component is a sum
of non-negative per-hop terms that depend only on the hop (distance, mode, how the ship left), never on the fuel
aboard, so whatever the later label can still do the earlier one can do at the same added cost, and Dijkstra pops
labels in non-decreasing cost. A label does not record the mode it arrived in
(the next hop's options and costs do not depend on it), so this stays exact with any set of modes. This keeps the
search small while staying exact. Worst case seen on an 80-waypoint system with a 400 tank and a 40-unit hold: about
2 s of CPU per plan. BURN makes more distinct tank levels reachable: in a synthetic benchmark (80 random waypoints, a
quarter or a tenth of them selling fuel, 400 tank, 40-unit hold) the worst plan took 1.5 s with CRUISE, BURN and
DRIFT against 0.7 s with CRUISE and DRIFT (mean 0.25-0.5 s against 0.06-0.13 s). The time-valued cost costs no
more: re-measured on one machine (40 plans each, speed 30, FUEL at 73), CRUISE+BURN+DRIFT took at worst 1.5-2.9 s
(mean 0.3-0.5 s) by time, before and after the change alike, and 0.5 / 1.2-1.6 / 2.2-2.3 s (mean 0.14 / 0.3 /
0.4-0.55 s) at a time value of 0.5 / 2 / 20 credits/s: a low value prunes more (BURN rarely pays, so fewer tank
levels), a high one plans like the fastest route.
"""
from actors.routing.cost import DEFAULT_FUEL_PRICE, CostModel
from actors.routing.escape import DRIFT_RESERVE, ESCAPE_STATIONS, escape_cargo, topped_up
from actors.routing.formulas import (
    FUEL_UNIT,
    PLANNED_MODES,
    distance,
    fuel_cost,
    pour_units,
    poured,
    round_half_up,
    travel_seconds,
)
from actors.routing.planner import plan_route
from actors.routing.route import Hop, Route, escape_fuel

__all__ = [
    "CostModel", "DEFAULT_FUEL_PRICE", "DRIFT_RESERVE", "ESCAPE_STATIONS", "FUEL_UNIT", "Hop", "PLANNED_MODES",
    "Route", "distance", "escape_cargo", "escape_fuel", "fuel_cost", "plan_route", "pour_units", "poured",
    "round_half_up", "topped_up", "travel_seconds",
]
