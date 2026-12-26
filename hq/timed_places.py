"""Where ships and waypoints are, from the cache, for the timed reads."""
from datetime import datetime, timedelta

from actors.scout import ScoutProbeState
from actors.timed_reads import ProbeAt
from runtime.cache import CacheReader

QUEUED_READ = timedelta(seconds=240)  # a probe inside a BACKGROUND read is not free before about this


def ship_present(reader: CacheReader, market: str, now: datetime) -> bool:
    return any(s.value.nav.status != "IN_TRANSIT" or s.value.nav.route.arrival <= now
               for s in reader.ships(waypoint=market))


def coords_of(reader: CacheReader, systems: set[str]) -> dict[str, tuple[int, int]]:
    known = (reader.waypoints(system) for system in systems)
    return {w.symbol: (w.x, w.y) for found in known if found is not None for w in found.value}


def _reading(probe: ScoutProbeState) -> bool:
    return probe.sub is not None and probe.sub.kind in ("fetch_market", "fetch_shipyard") and not probe.errand


def probe_at(reader: CacheReader, probe: ScoutProbeState, now: datetime) -> ProbeAt | None:
    cached = reader.ship(probe.ship)
    if cached is None or probe.paused:
        return None
    ship = cached.value
    free = max(now, ship.nav.route.arrival) if ship.nav.status == "IN_TRANSIT" else now
    if _reading(probe):
        free = max(free, now + QUEUED_READ)
    return ProbeAt(probe.ship, probe.system, frozenset(probe.markets), ship.nav.waypointSymbol, free,
                   ship.engine.speed)
