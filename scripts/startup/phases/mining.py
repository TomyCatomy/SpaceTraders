"""The mining site added to a running extraction that started without it, one member command a tick."""
from actors.extraction import ExtractionState, SiteSpec
from actors.extraction.setsite import given
from runtime.control import AddMembers, RemoveMembers, SetExtractionSale, StopOperation
from scripts.startup.actions import Action, wait
from scripts.startup.config import StartupConfig
from scripts.startup.crew import Crew, named_site
from scripts.startup.fleet import HAULERS, MINERS, SURVEYORS
from scripts.startup.observe import Observation
from scripts.startup.plan import wanted_goods
from scripts.startup.policy import MINING_STARTED
from scripts.startup.progress import Progress

SETTINGS = ("prefer_goods", "goods", "keep", "jettison", "backup")


def plan_inputs(obs: Observation, progress: Progress) -> list[str]:
    return list(wanted_goods(progress.plan, obs.chain)) if progress.plan else []


def add_mining(obs: Observation, progress: Progress, cfg: StartupConfig, op: ExtractionState) -> list[Action]:
    """
    What the running operation still lacks of its mining site, in order: the miners (they make the site, once
    surveys are cached), the surveyor, a store (a free hauler, if any), the goods to keep and survey for; with all
    there, the `mining_started` milestone.
    """
    miners = obs.classes().get(MINERS, [])[:cfg.miners]
    if not miners:
        return []
    site = next((s for s in op.sites if s.mode == "MINE"), None)
    spec = None
    if site is None:
        if obs.surveys < cfg.min_surveys or obs.sites is None:
            return [wait("extraction", f"mining follows: {obs.surveys} of {cfg.min_surveys} surveys cached")]
        spec = named_site({"mode": "MINE", "extractors": miners}, obs, cfg, progress.refused_sites,
                          plan_inputs(obs, progress))
        if spec is None:
            return [wait("extraction", "mining follows: no surveyed mining site to go to")]
        return _join(obs, progress, cfg, op, "extractor", miners, spec["waypoint"], mode="MINE", drift=spec["drift"])
    surveyors = obs.classes().get(SURVEYORS, [])
    if site.surveyor is None and surveyors:
        return _join(obs, progress, cfg, op, "surveyor", surveyors[:1], site.waypoint)
    spare = [h for h in obs.free(HAULERS)]
    if site.store is None and spare:
        return _join(obs, progress, cfg, op, "store", spare[:1], site.waypoint)
    settings = _settings(obs, progress, cfg, site.waypoint)
    if not _applied(site, settings):
        order = SetExtractionSale(actor_id=op.actor_id, site=site.waypoint, **settings)
        return [Action("extraction", f"set up mining at {site.waypoint}: {settings}", order)]
    return [Action("extraction", f"mining runs at {site.waypoint}", milestone=MINING_STARTED)]


def _settings(obs: Observation, progress: Progress, cfg: StartupConfig, waypoint: str) -> dict:
    """What a mining site the operation starts with would have (crew.named_site): keep and survey for the plan's
    goods it yields, overridden by the configured site params."""
    prefer = [g for g in plan_inputs(obs, progress) if g in _yields(obs, waypoint)]
    planned = {"prefer_goods": prefer, "goods": {g: "keep" for g in prefer}} if prefer else {}
    extra = cfg.extraction_site_params.get("MINE") or {}
    return {**planned, **{k: v for k, v in extra.items() if k in SETTINGS}}


def _applied(site: SiteSpec, settings: dict) -> bool:
    goods = {g.upper(): mode for mode in ("keep", "jettison") for g in settings.get(mode) or []}
    goods |= given(settings.get("goods"))
    return (bool(site.prefer_goods) or not settings.get("prefer_goods")) \
        and goods.items() <= site.goods.items() and given(settings.get("backup")).items() <= site.backup.items()


def _yields(obs: Observation, waypoint: str) -> set[str]:
    view = (obs.sites or {}).get("MINE")
    return {g for c in (view.choices if view else []) if c.waypoint == waypoint for g in c.goods}


def _join(obs: Observation, progress: Progress, cfg: StartupConfig, op: ExtractionState, role: str,
          ships: list[str], waypoint: str, **new_site) -> list[Action]:
    busy = [s for s in ships if s in obs.leased]
    if busy:
        return free_crew(obs, busy, Crew(ships, {}))
    since = progress.since("extraction", obs.now)
    if since is not None and since < cfg.fetch_retry:
        return [wait("extraction", f"the mining site's last command was {since:.0f} s ago")]
    progress.extraction_sites = [waypoint]
    order = AddMembers(operation_id=op.actor_id, role=role, ships=ships, site=waypoint, **new_site)
    return [Action("extraction", f"add {role} {ships} at {waypoint} to the extraction", order)]


def free_crew(obs: Observation, busy: list[str], crew: Crew) -> list[Action]:
    """A surveyor's survey tour ends once enough surveys are cached; crew ships the trade pool still holds are
    taken out of it (held; the job lifts the hold); other busy crew is waited for."""
    pool, in_pool = obs.trade_pool(), [s for s in busy if s in crew.from_pool]
    if pool is not None and any(s in pool.ships for s in in_pool):
        ships = [s for s in in_pool if s in pool.ships]
        return [Action("extraction:pool", f"take {ships} out of the trade pool {pool.actor_id} for the extraction",
                       RemoveMembers(operation_id=pool.actor_id, ships=ships))]  # held until the start lifts it
    tours = [s for s in obs.of_kind("sequence") if getattr(s, "ship", None) in busy]
    if tours:
        return [Action(f"cancel:{s.actor_id}", f"enough surveys: end the survey tour of {s.ship}",
                       StopOperation(operation_id=s.actor_id)) for s in tours]
    return [wait("extraction", f"waiting for the crew to be free: {busy}")]
