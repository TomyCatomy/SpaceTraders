"""BOOT, PROBES and FLEET: read the home system, park and buy probes, buy the extraction fleet (after TRADE)."""
from actors.fetch import FetchShipyardState, FetchWaypointsState
from scripts.startup.actions import Action, advance, wait
from scripts.startup.buying import owned, owned_outside_pool, park_yards, probes_wanted, purchase
from scripts.startup.config import PROBE, StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.common import fetch
from scripts.startup.progress import Phase, Progress


def boot(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """The home system's waypoints, then what each shipyard sells (static: no ship needed there)."""
    if obs.system is None:
        return [wait("boot", "no cached agent yet")]
    if obs.waypoints is None:
        return [fetch(obs, progress, cfg, "fetch:waypoints", f"read the waypoints of {obs.system}",
                      FetchWaypointsState(system=obs.system))]
    missing = [y for y in obs.shipyard_waypoints() if y not in obs.yards]
    if missing:
        return [fetch(obs, progress, cfg, f"fetch:shipyard:{y}", f"read what shipyard {y} sells",
                      FetchShipyardState(system=obs.system, waypoint=y)) for y in missing]
    return [advance(Phase.PROBES, f"home system {obs.system}: {len(obs.waypoints)} waypoints; shipyards {obs.yards}; "
                                  f"gate {obs.gate} complete={obs.gate_complete}; probes park at "
                                  f"{park_yards(obs, cfg)}")]


def probes(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """Probes until one is parked at each yard we buy from plus `scout_probes` (none sold here: go on)."""
    wanted, have = probes_wanted(obs, cfg), owned(obs, PROBE)
    if have >= wanted or not any(PROBE in types for types in obs.yards.values()):
        return [advance(Phase.TRADE, f"probes: {have} of {wanted} wanted (parked at {park_yards(obs, cfg)}, "
                                     f"{cfg.scout_probes} scouting)")]
    return [purchase(obs, progress, cfg, PROBE, wanted)]


def fleet(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """
    The extraction fleet, one type at a time in `extraction_fleet` order; types not sold here are left out. Ships the
    trade pool holds do not count (it keeps trading; the extraction takes only `pool_share` transports from it), so
    the order's target is the fleet's count of the type plus what is missing outside the pool.
    """
    sold = {t for types in obs.yards.values() for t in types}
    wanted = cfg.extraction_fleet(pooled=obs.trade_pool() is not None)
    for ship_type, count in wanted:
        missing = count - owned_outside_pool(obs, ship_type)
        if count > 0 and ship_type in sold and missing > 0:
            return [purchase(obs, progress, cfg, ship_type, owned(obs, ship_type) + missing)]
    have = {t: owned_outside_pool(obs, t) for t, _ in wanted}
    return [advance(Phase.EXTRACTION, f"extraction fleet bought: {have} (types not sold here: "
                                      f"{sorted({t for t, _ in wanted} - sold)})")]
