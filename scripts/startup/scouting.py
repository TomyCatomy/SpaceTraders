"""How many probes scout the home system: the fewest whose balanced shares keep every market re-read in time."""
import functools

from actors.scout.assign import _is_marketplace
from actors.scout.split import rotation_cost, split_tour
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation


def market_places(obs: Observation) -> tuple[tuple[str, int, int], ...]:
    return tuple(sorted((w.symbol, w.x, w.y) for w in obs.waypoints or [] if _is_marketplace(w)))


@functools.lru_cache(maxsize=64)
def scouts_for(places: tuple[tuple[str, int, int], ...], refresh: float, floor: int, ceiling: int) -> tuple[int, float]:
    """
    (probes, the longest rotation in seconds with that many). The smallest k whose `split_tour` (the closed tour cut
    into k arcs of about equal work, what the scout job's `system_shares` gives the probes) has no rotation longer than
    `refresh`: a probe re-reads each of its markets once per rotation. At least `floor`, at most `ceiling` (then the
    longest rotation may exceed `refresh`); never more than there are markets. No markets: (0, 0.0).
    """
    if not places:
        return 0, 0.0
    coords = {m: (x, y) for m, x, y in places}
    top = max(1, min(ceiling, len(places)))
    for k in range(max(1, min(floor, top)), top + 1):
        longest = max(rotation_cost(piece, coords) for piece in split_tour(list(coords), coords, k))
        if longest <= refresh:
            return k, longest
    return top, longest


def scout_count(obs: Observation, cfg: StartupConfig) -> int:
    return scouts_for(market_places(obs), cfg.scout_refresh, cfg.scout_probes, cfg.scout_probes_max)[0]


def scouting_note(obs: Observation, cfg: StartupConfig) -> str:
    """Why this many scouting probes, for the report."""
    places = market_places(obs)
    count, longest = scouts_for(places, cfg.scout_refresh, cfg.scout_probes, cfg.scout_probes_max)
    capped = " (capped by scout_probes_max)" if longest > cfg.scout_refresh else ""
    return (f"{len(places)} markets: {count} scouting probes, the longest rotation {longest:.0f} s against the "
            f"{cfg.scout_refresh:.0f} s refresh{capped}")
