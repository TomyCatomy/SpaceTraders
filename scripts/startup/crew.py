"""Which ships form the extraction operation, and its job params (the `extraction` job, actors/extraction/job.py)."""
from dataclasses import dataclass
from typing import Any

from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS, MINERS, SIPHONS, SURVEYORS
from scripts.startup.observe import Observation


@dataclass(frozen=True)
class Crew:
    ships: list[str]  # every ship the operation takes (the job declines while any is leased)
    params: dict[str, Any]  # the extraction job's params

    @property
    def first(self) -> str:
        """The ship the job is assigned on (it must be one of the named ships)."""
        return self.ships[0]


def extraction_crew(obs: Observation, cfg: StartupConfig, mine: bool = True) -> Crew | None:
    """
    One operation, as run live: a MINE site with the miners (first bought first) at the best ranked surveyed asteroid
    ("auto"), its store and the surveyor keeping its surveys valid; a SIPHON site with the siphon drones at the best
    gas giant ("auto") and the second store, if the system has a gas giant; the transports shared. Stores are the
    first haulers bought, transports the next. Without `mine` only the gas giant site. None when there is no site.
    """
    classes = obs.classes()
    miners, siphons = classes.get(MINERS, [])[:cfg.miners], classes.get(SIPHONS, [])[:cfg.siphons]
    surveyor = (classes.get(SURVEYORS) or [None])[0]
    haulers = classes.get(HAULERS, [])
    stores = iter(haulers[:cfg.stores])
    transports = haulers[cfg.stores:cfg.stores + cfg.transports]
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
    return Crew(ships=named + transports, params={"sites": sites, "transports": transports})
