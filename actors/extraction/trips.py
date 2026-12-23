"""A leg's node that knows its ship's hold, and how long a trip between two waypoints takes."""
from typing import Any

from actors.extract import ExtractCargoState
from actors.extraction.stand import SiteStandState
from actors.extraction.state import ExtractionState
from actors.routing import distance, travel_seconds
from actors.trade import cached_coords
from runtime.actor import StepContext


def coords_of(s: ExtractionState, ctx: StepContext) -> dict[str, tuple[int, int]]:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "waypoints") or s.system is None:
        return {}
    return cached_coords(reader, s.system)


def trip_seconds(s: ExtractionState, coords: dict, speed: int, start: str | None, dest: str) -> int:
    """The ship's one-way trip, BURN where the actor may burn (the shorter estimate: fewer units expected on
    arrival); 0 where a waypoint is not known."""
    if start not in coords or dest not in coords or start == dest:
        return 0
    mode = "BURN" if s.burn else "CRUISE"
    return travel_seconds(distance(coords[start], coords[dest]), max(1, speed), mode)


def leg_node(s: ExtractionState, ctx: StepContext, ship: str) -> Any | None:
    """The ship's running leg's innermost node that knows its hold (an extraction or a stand-by)."""
    leg = s.legs.get(ship)
    state = ctx.supervisor.get(leg) if leg and ctx.supervisor is not None else None
    if state is None or state.finished:
        return None
    nodes = [n for n in state.active_path() if isinstance(n, (ExtractCargoState, SiteStandState))]
    return nodes[-1] if nodes else None
