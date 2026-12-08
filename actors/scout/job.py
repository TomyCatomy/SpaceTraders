"""The `scout` job: each idle probe gets the markets no running probe covers."""
from datetime import timedelta
from typing import Any

from actors.jobs import JOBS, JobContext, ShipInfo
from actors.scout.assign import DEFAULT_REFRESH, _is_marketplace, _is_shipyard, assign_markets
from actors.scout.markets_state import ScoutMarketsState
from actors.scout.probe_state import ScoutProbeState
from runtime.state import BaseState


def is_probe(ship: ShipInfo) -> bool:
    """Ships the scout job takes: no fuel tank (probes) or registered as SATELLITE."""
    return ship.fuel_capacity == 0 or ship.role == "SATELLITE"


def covered_markets(actors: list[BaseState], system: str) -> tuple[set[str], bool]:
    """
    Markets of `system` that running actors already scout: the rotations of running ScoutProbes, and of the
    probes a ScoutMarkets is about to restart. Also whether a probe is discovering the system's markets.
    """
    live = [actor for actor in actors if not actor.finished and getattr(actor, "system", None) == system]
    probes = [actor for actor in live if isinstance(actor, ScoutProbeState)]
    covered = {market for probe in probes for market in probe.markets}
    covered |= {market for actor in live if isinstance(actor, ScoutMarketsState)
                for ship in actor.restart_at for market in actor.assignment.get(ship, [])}
    return covered, any(not probe.markets for probe in probes)


def scout_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> ScoutProbeState | None:
    """
    Scout markets with a probe until cancelled. Params (all optional): `system` (default and only allowed value: the
    ship's own; probes do not jump), `markets` (allow-list of market symbols), `refresh` (seconds, default 900).

    Takes only probes (`is_probe`). Markets come from the cached waypoint list of the system; when the cache has
    none yet, the first probe gets a discovery job (fetch the waypoints into the cache, then DONE) and the others
    decline until it is done. Coordination without a shared parent: markets already in the rotation of a running
    scout probe (`covered_markets`) are left out, and the uncovered ones are split between this ship and the other
    idle probes of the system (`JobContext.idle_ships`) with `assign_markets`; this ship takes its share. The next
    idle probe then sees this one's markets covered and takes the rest. Declines without a cache, in another system,
    when every market is covered, and when this ship's share is empty (more probes than uncovered markets).
    """
    system = params.get("system") or ship.system
    if not is_probe(ship) or system != ship.system or not hasattr(context.reader, "waypoints"):
        return None
    refresh = timedelta(seconds=params["refresh"]) if params.get("refresh") else DEFAULT_REFRESH
    covered, discovering = covered_markets(context.running(), system)
    known = context.reader.waypoints(system)
    if known is None:  # no complete waypoint list cached: find the markets first, with one probe
        return None if discovering else ScoutProbeState(ship=ship.symbol, system=system, markets=[], refresh=refresh)
    coords = {w.symbol: (w.x, w.y) for w in known.value}
    uncovered = _uncovered(known.value, covered, set(params.get("markets") or []))
    if not uncovered or ship.waypoint not in coords:
        return None
    rotation = _rotation(ship, uncovered, coords, context)
    if not rotation:
        return None
    shipyards = [w.symbol for w in known.value if _is_shipyard(w) and w.symbol in rotation]
    return ScoutProbeState(ship=ship.symbol, system=system, markets=rotation, refresh=refresh, shipyards=shipyards)


def _uncovered(waypoints: list, covered: set[str], allowed: set[str]) -> list[str]:
    """Marketplaces no running probe covers, within `allowed` (all if empty)."""
    return [w.symbol for w in waypoints
            if _is_marketplace(w) and w.symbol not in covered and (not allowed or w.symbol in allowed)]


def _rotation(ship: ShipInfo, uncovered: list[str], coords: dict[str, tuple[int, int]],
              context: JobContext) -> list[str] | None:
    """This ship's share of `uncovered`, split with the other idle probes of its system."""
    positions = {other.symbol: other.waypoint for other in context.idle_ships.values()
                 if is_probe(other) and other.system == ship.system and other.waypoint in coords}
    positions[ship.symbol] = ship.waypoint
    return assign_markets(positions, uncovered, coords).get(ship.symbol)


JOBS.register("scout", scout_job, "keep market prices fresh with probes, each taking markets no running probe "
                                  "covers (params: system, markets, refresh)", wants_context=True)
