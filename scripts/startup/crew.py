"""Which ships form the extraction operation, and its job params (the `extraction` job, actors/extraction/job.py)."""
from dataclasses import dataclass
from typing import Any

from runtime.control import SlotEntry, StartOperation
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS, MINERS, SIPHONS, SURVEYORS
from scripts.startup.observe import Observation


@dataclass(frozen=True)
class Crew:
    ships: list[str]  # every ship the operation takes (the job declines while any is leased)
    params: dict[str, Any]  # the extraction job's params
    from_pool: tuple[str, ...] = ()  # the ships among `ships` that the trade pool holds (taken out before the job)

    @property
    def first(self) -> str:
        """The ship the job is assigned on (it must be one of the named ships)."""
        return self.ships[0]


def start_command(crew: Crew, labels: list[str]) -> StartOperation:
    """The crew as a `StartOperation` of kind `extraction`: each site's ships by role, the site named `auto` (the job
    ranks the sites) and told apart by its mode, the transports shared."""
    ships: dict[str, list[SlotEntry | str]] = {}
    for spec in crew.params["sites"]:
        at = {"site": spec["waypoint"], "mode": spec["mode"]}
        ships.setdefault("extractor", []).extend(SlotEntry(ship=s, **at) for s in spec["extractors"])
        for role in ("store", "surveyor"):
            if spec.get(role):
                ships.setdefault(role, []).append(SlotEntry(ship=spec[role], **at))
    ships["transport"] = list(crew.params["transports"])
    sites = [{"waypoint": s["waypoint"], "mode": s["mode"], "drift": s["drift"]} for s in crew.params["sites"]]
    return StartOperation(kind="extraction", ships=ships, params={"sites": sites}, labels=labels)


def extraction_crew(obs: Observation, cfg: StartupConfig, mine: bool = True) -> Crew | None:
    """
    One operation, as run live: a MINE site with the miners (first bought first) at the best ranked surveyed asteroid
    ("auto"), its store and the surveyor keeping its surveys valid; a SIPHON site with the siphon drones at the best
    gas giant ("auto") and the second store, if the system has a gas giant; the transports shared. Stores are the
    first haulers bought, transports the next; haulers the trade pool holds are not taken, except `pool_share` of them
    when too few others exist (`pool_ships`). Without `mine` only the gas giant site. None when there is no site.
    """
    classes = obs.classes()
    miners, siphons = classes.get(MINERS, [])[:cfg.miners], classes.get(SIPHONS, [])[:cfg.siphons]
    surveyor = (classes.get(SURVEYORS) or [None])[0]
    pool = obs.trade_pool()
    outside = [h for h in classes.get(HAULERS, []) if pool is None or h not in pool.ships]
    wanted = cfg.stores + cfg.transports
    taken = pool_ships(obs, pool, min(cfg.pool_share(), wanted - len(outside[:wanted])))
    haulers = outside[:wanted] + taken
    stores = iter(haulers[:cfg.stores])
    transports = haulers[cfg.stores:wanted]
    sites = []
    if miners and mine:
        sites.append({"extractors": miners, "mode": "MINE", "store": next(stores, None), "surveyor": surveyor})
    if siphons and any(w.type == "GAS_GIANT" for w in obs.waypoints or []):
        sites.append({"extractors": siphons, "mode": "SIPHON", "store": next(stores, None)})
    if not sites:
        return None
    sites = [{**{k: v for k, v in site.items() if v is not None}, "waypoint": "auto", "drift": cfg.extraction_drift}
             for site in sites]
    named = [s for site in sites for s in [*site["extractors"], site.get("store"), site.get("surveyor")] if s]
    return Crew(ships=named + transports, params={"sites": sites, "transports": transports},
                from_pool=tuple(s for s in haulers if s in taken))


def pool_ships(obs: Observation, pool, count: int) -> list[str]:
    """`count` ships of the trade pool to take out: those with nothing aboard first, then the last bought."""
    if pool is None or count <= 0:
        return []
    ships = [s for s in reversed(pool.ships) if s in obs.ships and s in obs.classes().get(HAULERS, [])]
    return sorted(ships, key=lambda s: obs.ships[s].cargo_units > 0)[:count]
