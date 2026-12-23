"""Which ships form the extraction operation, and its job params (the `extraction` job, actors/extraction/job.py)."""
from dataclasses import dataclass
from typing import Any, Sequence

from scripts.startup.api import SlotEntry, StartOperation
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS, MINERS, SIPHONS, SURVEYORS
from scripts.startup.observe import Observation
from scripts.startup.sites import SiteChoice, usable_choice

KEEP = "keep"  # the mode of a good the site holds back
SITE_PARAMS = ("prefer_goods", "goods", "jettison", "backup", "keep")  # the site's job params the config can set


@dataclass(frozen=True)
class Crew:
    ships: list[str]  # every ship the operation takes (the job declines while any is leased)
    params: dict[str, Any]  # the extraction job's params
    from_pool: tuple[str, ...] = ()  # the ships among `ships` that the trade pool holds (taken out before the job)

    @property
    def first(self) -> str:
        """The ship the job is assigned on (it must be one of the named ships)."""
        return self.ships[0]


def start_command(crew: Crew, labels: list[str], route_trade: bool = False) -> StartOperation:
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
    sites = [{"waypoint": s["waypoint"], "mode": s["mode"], "drift": s["drift"],
              **{k: s[k] for k in SITE_PARAMS if s.get(k)}} for s in crew.params["sites"]]
    params = {"sites": sites, **({"route_trade": True} if route_trade else {})}
    return StartOperation(kind="extraction", ships=ships, params=params, labels=labels)


def extraction_crew(obs: Observation, cfg: StartupConfig, mine: bool = True, refused: dict[str, int] | None = None,
                    inputs: Sequence[str] = ()) -> Crew | None:
    """
    One operation, as run live: a MINE site with the miners (first bought first) at the best ranked surveyed asteroid
    ("auto"), its store and the surveyor keeping its surveys valid; a SIPHON site with the siphon drones at the best
    gas giant ("auto") and the second store, if the system has a gas giant; the transports shared. Stores are the
    first haulers bought, transports the next; haulers the trade pool holds are not taken, except `pool_share` of them
    when too few others exist (`pool_ships`). Without `mine` only the gas giant site. None when there is no site.
    With the observed `sites` each site is named: the best one its ships reach (cruising before drifting; one that
    `refused` starts counted against twice is passed over; of the rest the one yielding most of the `inputs` goods,
    the plan's wanted goods, and then its surveyor keeps surveys with them: `prefer_goods`), a mode with none
    left is left out; without them "auto".
    """
    classes = obs.classes()
    miners, siphons = classes.get(MINERS, [])[:cfg.miners], classes.get(SIPHONS, [])[:cfg.siphons]
    surveyor = (classes.get(SURVEYORS) or [None])[0]
    miners = site_miners(obs, cfg, miners, refused or {}, inputs)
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
    sites = [named_site(site, obs, cfg, refused or {}, inputs) for site in sites]
    sites = [site for site in sites if site is not None]
    if not sites:
        return None
    named = [s for site in sites for s in [*site["extractors"], site.get("store"), site.get("surveyor")] if s]
    return Crew(ships=named + transports, params={"sites": sites, "transports": transports},
                from_pool=tuple(s for s in haulers if s in taken))


def site_miners(obs: Observation, cfg: StartupConfig, miners: list[str], refused: dict[str, int],
                inputs: Sequence[str]) -> list[str]:
    """The first mining site's share of the `miners`: all of them when it yields every wanted good (or one site is
    all there may be), else an equal share, the others waiting for further sites (phases/mining.py)."""
    best = usable_choice((obs.sites or {}).get("MINE"), refused, inputs, [*miners, *first_surveyor(obs)])
    if best is None or set(inputs) <= set(best.goods):
        return miners
    return miners[:share(cfg, miners)]


def first_surveyor(obs: Observation) -> list[str]:
    return obs.classes().get(SURVEYORS, [])[:1]


def share(cfg: StartupConfig, miners: list[str]) -> int:
    return max(1, -(-len(miners) // max(1, cfg.mine_sites)))


def named_site(site: dict[str, Any], obs: Observation, cfg: StartupConfig, refused: dict[str, int],
           inputs: Sequence[str] = ()) -> dict | None:
    """The site spec with its waypoint and drift: the best usable choice, or "auto" without observed sites."""
    extra = cfg.extraction_site_params.get(site["mode"]) or {}
    spec = {**{k: v for k, v in extra.items() if k in SITE_PARAMS}, **{k: v for k, v in site.items() if v is not None}}
    if obs.sites is None:
        return {**spec, "waypoint": "auto", "drift": cfg.extraction_drift}
    ships = [*site["extractors"], *(first_surveyor(obs) if site["mode"] == "MINE" else [])]
    choice: SiteChoice | None = usable_choice(obs.sites.get(site["mode"]), refused, inputs, ships)
    if choice is None:
        return None
    prefer = [g for g in inputs if g in choice.goods] if site["mode"] == "MINE" else []
    keep = {"goods": {g: KEEP for g in prefer}} if prefer else {}
    return {**({"prefer_goods": prefer} if prefer else {}), **keep, **spec, "waypoint": choice.waypoint,
            "drift": choice.drift}


def pool_ships(obs: Observation, pool, count: int) -> list[str]:
    """`count` ships of the trade pool to take out: those with nothing aboard first, then the last bought."""
    if pool is None or count <= 0:
        return []
    ships = [s for s in reversed(pool.ships) if s in obs.ships and s in obs.classes().get(HAULERS, [])]
    return sorted(ships, key=lambda s: obs.ships[s].cargo_units > 0)[:count]
