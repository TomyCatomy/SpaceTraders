"""How long probes take inside a system: from a yard to the gate, and the buying probe to its yard (pure)."""
import math
from typing import Any

from actors.explore.state import PROBE, ExploreState, Step
from actors.routing.formulas import travel_seconds

PROBE_SPEED = 9


def _yard(reader: Any, system: str) -> tuple[str | None, dict[str, tuple[int, int]]]:
    """The cheapest probe shipyard of `system` (None where not known) and the system's coordinates."""
    known = reader.waypoints(system)
    coords = {} if known is None else {w.symbol: (w.x, w.y) for w in known.value}
    yards = [p.shipyard for p in reader.ship_prices(PROBE, system=system)]
    return (yards[0] if yards and yards[0] in coords else None), coords


def _seconds(coords: dict[str, tuple[int, int]], origin: str, dest: str) -> int:
    return 0 if origin == dest else travel_seconds(math.dist(coords[origin], coords[dest]), PROBE_SPEED)


def to_gate(reader: Any, system: str, gate: str) -> int:
    """Seconds from the cheapest probe shipyard of `system` to its gate (0 where not known)."""
    yard, coords = _yard(reader, system)
    return 0 if yard is None or gate not in coords else _seconds(coords, yard, gate)


def buyer_flight(s: ExploreState, reader: Any, system: str) -> int:
    """Seconds until a probe of ours in `system` is at its cheapest yard: the nearest one's flight (0 if not known)."""
    yard, coords = _yard(reader, system)
    if yard is None:
        return 0
    ships = [reader.ship(p.ship) for p in s.fleet.values()
             if p.system == system and p.step not in (Step.TRAVELLING, Step.LOST)]
    places = [ship.value.nav.waypointSymbol for ship in ships if ship is not None]
    return min((_seconds(coords, place, yard) for place in places if place in coords), default=0)
