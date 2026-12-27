"""Which waypoints of a system are shipyards, and the nearest of them."""
from actors.routing import distance
from models.systems.waypoint import Waypoint
from runtime.actor import StepContext


def yards_in(ctx: StepContext, system: str, waypoints: list[Waypoint]) -> list[str]:
    """Waypoints with the SHIPYARD trait, or a cached shipyard (an uncharted waypoint lists no traits)."""
    reader = getattr(ctx.cache, "reader", None)
    cached = set() if reader is None else set(reader.shipyards(system))
    return [w.symbol for w in waypoints
            if w.symbol in cached or any(t.symbol == "SHIPYARD" for t in w.traits or [])]


def nearest(waypoints: list[Waypoint], yards: list[str], start: str) -> str:
    coords = {w.symbol: (w.x, w.y) for w in waypoints}
    here = coords.get(start)
    return min(yards, key=lambda w: (0.0 if here is None else distance(here, coords[w]), w))
