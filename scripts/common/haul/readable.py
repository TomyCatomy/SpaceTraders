"""Whether a market's price can be read soon enough to wait for (pure)."""
import math

from scripts.common.haul.hq import Vessel
from scripts.common.haul.model import system_of
from scripts.common.haul.universe import Universe

PROBE_SPEED = 9  # a probe's engine
DEPARTURE = 45.0  # seconds a departure's requests take (HQ's errands count the same)


def readable(market: str, fleet: list[Vessel], universe: Universe, seconds: float) -> bool:
    """A ship is at `market` (or flying to it), or a probe (no hold) of its system can fly there, CRUISE, within
    `seconds`."""
    for ship in fleet:
        at = ship.location.waypoint
        if at == market:
            return True
        if ship.cargo.capacity or ship.location.system != system_of(market):
            continue
        if at in universe.coords and market in universe.coords:
            distance = max(1, round(math.dist(universe.coords[at], universe.coords[market])))
            if DEPARTURE + distance * 25 / PROBE_SPEED + 15 <= seconds:
                return True
    return False
