"""The planner's search: labels, departures from a waypoint, and the route a label leads back to."""
from typing import Iterable, Mapping

from actors.routing.formulas import FUEL_UNIT, PLANNED_MODES, distance, fuel_cost, travel_seconds
from actors.routing.route import Hop, Route

Label = tuple[str, int, int, bool]  # (waypoint, fuel in the tank, FUEL units in the hold, bought FUEL already)


# How the ship leaves a waypoint: (tank, hold, bought already, refuelled from the market, bought FUEL here, units
# moved from the hold into the tank).
Leave = tuple[int, int, bool, bool, bool, int]


def _unconstrained_modes(modes: tuple[str, ...], fuel_capacity: int) -> tuple[str, ...]:
    """Without a fuel constraint DRIFT is only slower. A tankless ship (a probe) cruises: it is not known whether the
    game lets one BURN (unchecked live), and CRUISE costs it nothing either."""
    fast = tuple(m for m in modes if m != "DRIFT")
    return fast if fuel_capacity > 0 and fast else ("CRUISE",)


def _checked_modes(modes: Iterable[str]) -> tuple[str, ...]:
    """The modes in planning order (CRUISE, BURN, DRIFT: on equal cost, the earlier mode's hop wins)."""
    wanted = set(modes)
    if not wanted or not wanted <= set(PLANNED_MODES):
        raise ValueError(f"cannot plan with flight modes {sorted(wanted)}; the planner knows {PLANNED_MODES}")
    return tuple(m for m in PLANNED_MODES if m in wanted)


def _departures(here: str, tank: int, cargo: int, bought: bool, unconstrained: bool, stations: frozenset[str],
                fuel_capacity: int, hold: int) -> list[Leave]:
    """
    Each way to leave `here`: with what is on board; where fuel is sold, with a full tank, and at the first such
    station with a full hold of FUEL (not optional there: it only adds fuel, and is cut to what the route uses
    afterwards); where fuel is not sold, after moving 1, 2, ... whole units from the hold into the tank.
    """
    if unconstrained:
        return [(tank, cargo, bought, False, False, 0)]
    if here in stations:
        return _station_departures(tank, hold if not bought else cargo, not bought, fuel_capacity)
    pours = range(1, min(cargo, (fuel_capacity - tank) // FUEL_UNIT) + 1)
    return [(tank, cargo, bought, False, False, 0)] + [
        (tank + units * FUEL_UNIT, cargo - units, bought, False, False, units) for units in pours]


def _station_departures(tank: int, cargo: int, buys: bool, fuel_capacity: int) -> list[Leave]:
    """At a fuel station: as it is or with a full tank; `buys` (the first station) fills the hold too."""
    leaving = [(tank, cargo, True, False, buys, 0)]
    if tank < fuel_capacity:
        leaving.append((fuel_capacity, cargo, True, True, buys, 0))
    return leaving


def _route(coords: Mapping[str, tuple[int, int]], parent: dict, label: Label, speed: int, fuel_capacity: int,
           arrival_fuel: int, last_pour: int, dest_sells_fuel: bool) -> Route:
    """
    Rebuild the hops ending at `label`. What the ship does before leaving waypoint w (refuel, buy, pour) it does on
    arrival there, so it goes on the hop to w (or on a hop to the start, for the start).
    """
    edges = _edges(parent, label)
    # At each edge's origin: [refuel from the market, FUEL units bought, units moved from the hold into the tank].
    actions = [[leave[3], 0, leave[5]] for _, _, leave, _ in edges]
    last_pour = _cut_purchase(edges, actions, last_pour, arrival_fuel, 0 if dest_sells_fuel else fuel_capacity)
    refuel, buy, pour = actions[0]
    hops = [Hop(waypoint=edges[0][0][0], refuel=refuel, buy_fuel=buy, cargo_refuel=pour)] if any(actions[0]) else []
    for i, (frm, to, _, mode) in enumerate(edges):
        dist = distance(coords[frm[0]], coords[to[0]])
        refuel, buy, pour = actions[i + 1] if i + 1 < len(edges) else (False, 0, last_pour)
        hops.append(Hop(waypoint=to[0], refuel=refuel, fuel=fuel_cost(dist, mode, fuel_capacity),
                        seconds=travel_seconds(dist, speed, mode), mode=mode, buy_fuel=buy, cargo_refuel=pour))
    return Route(hops=hops)


def _edges(parent: dict, label: Label) -> list[tuple[Label, Label, Leave, str]]:
    """The edges (from, to, how it left `from`, mode) from the start to `label`."""
    edges = []
    while label in parent:
        prev, leave, mode = parent[label]
        edges.append((prev, label, leave, mode))
        label = prev
    return edges[::-1]


def _cut_purchase(edges: list, actions: list[list], last_pour: int, arrival_fuel: int, top_up_to: int) -> int:
    """
    Set the FUEL purchase (the search bought a full hold) to what the route uses, in `actions`, and return the units
    to move into the tank on arrival.

    The route uses bought fuel if, after buying, it moves cargo fuel into the tank on the way, or needs cargo fuel
    on arrival to keep the reserve. Then it buys what those take plus enough to top the tank up on arrival, less
    what the hold had already, within the room in the hold. Only whole units move into the tank, so the tank ends
    less than one unit (`FUEL_UNIT`) short of full and the hold empty of the fuel it bought. Otherwise it buys
    nothing. FUEL the hold had before is moved into the tank on arrival as far as it fits whole. `top_up_to` is the
    tank's capacity, or 0 at a destination that sells fuel (no top-up from the hold there).
    """
    buy_at = next((i for i, (_, _, leave, _) in enumerate(edges) if leave[4]), None)
    if buy_at is None:
        return last_pour
    final_tank = edges[-1][1][1]
    before, full = edges[buy_at][0][2], edges[buy_at][1][2]  # units in the hold on arrival there, after buying
    moved_after = sum(a[2] for a in actions[buy_at + 1:])
    top_up = max(0, top_up_to - final_tank) // FUEL_UNIT
    if moved_after > 0 or final_tank < arrival_fuel:
        actions[buy_at][1] = min(full, moved_after + top_up) - before if moved_after + top_up > before else 0
    return min(before + actions[buy_at][1] - moved_after, top_up)
