"""The `scout` job: each idle probe of a system gets a fair share of its markets."""
from datetime import timedelta
from typing import Any

from actors.jobs import JOBS, JobContext, ShipInfo
from actors.scout.assign import DEFAULT_REFRESH, _is_marketplace, _is_shipyard, assign_markets
from actors.scout.peers import covered_markets, system_shares
from actors.scout.probe_state import ScoutProbeState
from actors.scout.worth import idle_markets


def is_probe(ship: ShipInfo) -> bool:
    """Ships the scout job takes: no fuel tank (probes) or registered as SATELLITE."""
    return ship.fuel_capacity == 0 or ship.role == "SATELLITE"


def scout_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> ScoutProbeState | None:
    """
    Scout markets with a probe until cancelled. Params (all optional): `system` (default and only allowed value: the
    ship's own; probes do not jump), `markets` (allow-list of market symbols), `refresh` (seconds, default 900).

    Takes only probes (`is_probe`). Markets come from the cached waypoint list of the system; when the cache has
    none yet, the first probe gets a discovery job (fetch the waypoints into the cache, then DONE) and the others
    decline until it is done. Then, without an allow-list, the probe is `balanced`: its share comes from
    `system_shares` over the running balanced probes of the system, the other idle probes there
    (`JobContext.idle_ships`) and this ship, so it gets a share even when every market is covered, and the running
    probes give up that share at their next market (each computes the same split). With an allow-list, the allowed
    markets no running probe covers are split between the idle probes (`assign_markets`) and the probe keeps its
    share as given. Declines without a cache, in another system, and when this ship's share is empty (more probes
    than markets).
    """
    system = params.get("system") or ship.system
    if not is_probe(ship) or system != ship.system or not hasattr(context.reader, "waypoints"):
        return None
    refresh = timedelta(seconds=params["refresh"]) if params.get("refresh") else DEFAULT_REFRESH
    known = context.reader.waypoints(system)
    if known is None:  # no complete waypoint list cached: find the markets first, with one probe
        _, discovering = covered_markets(context.running(), system)
        return None if discovering else ScoutProbeState(ship=ship.symbol, system=system, markets=[], refresh=refresh)
    coords = {w.symbol: (w.x, w.y) for w in known.value}
    if ship.waypoint not in coords:
        return None
    allowed = set(params.get("markets") or [])
    rotation = _allowed_share(ship, known.value, allowed, context) if allowed else _share(ship, known.value, context)
    if not rotation:
        return None
    shipyards = [w.symbol for w in known.value if _is_shipyard(w) and w.symbol in rotation]
    return ScoutProbeState(ship=ship.symbol, system=system, markets=rotation, refresh=refresh, shipyards=shipyards,
                           balanced=not allowed)


def _newcomers(ship: ShipInfo, context: JobContext, coords: set[str]) -> dict[str, str]:
    """This ship and the other idle probes of its system: ship -> where it is."""
    idle = {other.symbol: other.waypoint for other in context.idle_ships.values()
            if is_probe(other) and other.system == ship.system and other.waypoint in coords}
    return {**idle, ship.symbol: ship.waypoint}


def _share(ship: ShipInfo, waypoints: list, context: JobContext) -> list[str] | None:
    newcomers = _newcomers(ship, context, {w.symbol for w in waypoints})
    skip = idle_markets(context.reader, waypoints)
    return system_shares(ship.system, waypoints, context.running(), newcomers, skip).get(ship.symbol)


def _allowed_share(ship: ShipInfo, waypoints: list, allowed: set[str], context: JobContext) -> list[str] | None:
    """This ship's share of the allowed markets no running probe covers, split with the other idle probes."""
    covered, _ = covered_markets(context.running(), ship.system)
    uncovered = [w.symbol for w in waypoints if _is_marketplace(w) and w.symbol not in covered and w.symbol in allowed]
    coords = {w.symbol: (w.x, w.y) for w in waypoints}
    return assign_markets(_newcomers(ship, context, set(coords)), uncovered, coords).get(ship.symbol)


JOBS.register("scout", scout_job, "keep market prices fresh with probes, each scouting a fair share of its system's "
                                  "markets, re-cut as probes come and go (params: system, markets, refresh)",
              wants_context=True)
