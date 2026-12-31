"""The freighter's sellers, and their shipyard prices kept fresh, so an order goes where it is cheapest: a yard with a
ship of ours is read again every `yard_refresh` (a probe is kept at each: `stationing.py`)."""
from scripts.common.actions import Action
from scripts.common.api import StartActor
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress


async def keep_yard_prices(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    g = progress.growth
    if g.yards_at is not None and (look.now - g.yards_at).total_seconds() < cfg.yard_refresh:
        return []
    g.yards_at = look.now
    ours = {s.waypoint for s in look.ships if s.nav_status != "IN_TRANSIT"}
    return [_read(w) for w in await seller_yards(hq, look, progress, cfg) if w in ours]


async def seller_known(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> bool:
    """A price was seen somewhere, or a known shipyard lists the freighter."""
    if await hq.ship_type_prices(cfg.freighter_type):
        return True
    listed = any(cfg.freighter_type in f.shipyards for f in progress.systems.values())
    return listed or bool(await seller_yards(hq, look, progress, cfg))


async def seller_yards(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[str]:
    """Every known shipyard that sells the freighter: listed in home or a reached system, or priced; home's first."""
    reached = [s for s, f in progress.systems.items() if f.reached and cfg.freighter_type in f.shipyards]
    found = []
    for system in dict.fromkeys([look.system, *reached]):
        found += [y.symbol for y in await hq.shipyards(system)
                  if any(t.type == cfg.freighter_type for t in y.shipyard.shipTypes)]
    priced = [p.shipyard for p in await hq.ship_type_prices(cfg.freighter_type) if p.shipyard]
    return list(dict.fromkeys([*found, *priced]))


def _read(waypoint: str) -> Action:
    state = {"kind": "fetch_shipyard", "system": waypoint.rsplit("-", 1)[0], "waypoint": waypoint, "max_age": None}
    return Action(f"yard:{waypoint}", f"read the freighter price at {waypoint}", StartActor(state=state), quiet=True)
