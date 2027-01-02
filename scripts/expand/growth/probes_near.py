"""Which seller yards have their probe (staying, on its way or ordered), and the nearest probe to be had for one."""
from scripts.common.api import RunningActor, ShipInfo
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.markets.paths import gate_path, system_of
from scripts.expand.progress import ExpandProgress


def covered(actors: list[RunningActor]) -> dict[str, str | None]:
    """Waypoint -> the ship staying or on its way to stay there (None: still being bought)."""
    found: dict[str, str | None] = {}
    for actor in actors:
        if actor.kind == "stay" and actor.at:
            found[actor.at] = actor.ship
        elif actor.kind in ("station", "buy_ships"):
            for then in actor.then if isinstance(actor.then, list) else [actor.then]:
                params = (then or {}).get("params") or {}
                if params.get("stay"):
                    found.setdefault(params["waypoint"], actor.ship)
    return found


async def nearest(hq: ExpandHq, look: Look, progress: ExpandProgress, waypoint: str,
                  taken: set[str | None]) -> ShipInfo | None:
    """The probe fewest jumps from `waypoint` (one there first, then a free one before an explorer): a free one, or
    one of the exploration's that is not flying."""
    explorers = set() if look.running is None else {m.ship for m in look.running.ships}
    flying = set() if look.view is None else {p.ship for p in look.view.probes if p.step == "TRAVELLING"}
    probes = [s for s in look.ships if (s.frame == "FRAME_PROBE" or s.role == "SATELLITE") and s.symbol not in taken
              and s.symbol not in flying and s.symbol not in look.scouts
              and (s.symbol in explorers or s.symbol not in look.leased)]
    known, read, found = {look.system, *progress.systems}, {}, []
    jumps: dict[str, int | None] = {}
    for ship in probes:
        if ship.system not in jumps:
            path = await gate_path(hq, ship.system, system_of(waypoint), known, read)
            jumps[ship.system] = None if path is None else len(path)
        if jumps[ship.system] is not None:
            key = (jumps[ship.system], ship.waypoint != waypoint, ship.symbol in explorers, ship.symbol)
            found.append((key, ship))
    return min(found, key=lambda f: f[0])[1] if found else None
