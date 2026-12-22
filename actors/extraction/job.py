"""The `extraction` and `survey_sites` jobs."""
from typing import Any

from actors.extract import MINE, SIPHON, extractor_mounts
from actors.extraction.access import Craft, craft_of
from actors.extraction.candidates import DEFAULT_MAX_DISTANCE, survey_candidates, within_reach
from actors.extraction.rank import HAUL_TIME_VALUE, Hauler, rank_sites
from actors.extraction.refusals import check_return
from actors.extraction.sell_here import resolve_sell_at
from actors.extraction.site import AUTO, DEFAULT_SURVEYS, HERE, JETTISON, KEEP, TRANSPORT, SiteSpec
from actors.extraction.state import DEFAULT_MIN_VALUE_SHARE, ExtractionState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.sequence import SequenceState
from actors.survey import SurveyState
from runtime.leases import ship_lease


def extraction_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> ExtractionState | None:
    """
    Run extraction sites. Params: `sites`, a list of {`extractor` (or `extractors`), `mode` (MINE / SIPHON; default
    from the extractor's mounts if it is idle, else MINE), `waypoint` (default "auto": the best ranked site of the
    mode that the site's named ships can reach, `rank_sites`, from cached surveys and prices), `store`, `surveyor`,
    `surveys` (valid surveys to keep, default DEFAULT_SURVEYS), `prefer_goods` (the surveyor keeps its surveys with
    one of these goods; the extractors already use the survey worth most), `goods` (good -> its own mode:
    transport, here, best, auto, keep or jettison, over the site's `sale`), `keep` / `jettison` (lists: goods with
    that mode; kept goods are held in the store, else in their extractors' holds, and carried out only to a contract
    or supply diversion; jettisoned goods are dumped right after extraction, never FUEL), `backup` (kept good -> what
    happens to it with no room to keep it: transport, here, best or jettison; default the site's sale), `drift` (a
    far site: its extractors, store and surveyor fly there keeping only the fuel to DRIFT out where no CRUISE
    escape fits, in the tank or as FUEL in the hold; default false), `want_store` (default true: without `store`,
    borrow one; false: no store), `min_value`
    (keep goods worth at least this per unit; default `min_value_share` x the site's best good), `sale`
    (who sells the yield, actors/extraction/sale.py: "transport", the default, a store and transports; "here": no
    store, the extractors sell their own cargo at the markets within SELL_HERE_DISTANCE that buy what the site
    yields, ValueError if the cache knows none; "auto": here, or transports once they net 25% more; "best": the
    extractors carry their cargo on a sale route, discouraged; `sell_here: true` means "here")}; `transports`
    (ship list), `transports_wanted` (borrow pool ships until this many
    transports; a site without `store` borrows one too), `burn` (default true), `time_value` (credits/s, default
    HAUL_TIME_VALUE), `max_trips` (stop after this many sale trips; default: run until cancelled), `hauler_speed`
    / `hauler_capacity` (for "auto": the transport assumed, default 15 / 40), `min_value_share` (default
    DEFAULT_MIN_VALUE_SHARE, 0.35).
    The offered ship must be one of the named ships. Declines while any named ship is leased, or when "auto" finds
    no ranked site; raises ValueError on a malformed request (shown by HQ's `POST /operations`).
    """
    hauler = Hauler(int(params.get("hauler_speed", 15)), int(params.get("hauler_capacity", 40)))
    time_value = float(params.get("time_value", HAUL_TIME_VALUE))
    sites = [_site(spec, ship, context, hauler, time_value) for spec in params.get("sites") or []]
    if not sites:
        raise ValueError("no sites given")
    if any(site is None for site in sites):
        return None
    state = ExtractionState(sites=sites, transports=list(params.get("transports") or []), system=ship.system,
                            transports_wanted=int(params.get("transports_wanted", 0)),
                            burn=bool(params.get("burn", True)), time_value=time_value,
                            max_trips=params.get("max_trips"),
                            min_value_share=float(params.get("min_value_share", DEFAULT_MIN_VALUE_SHARE)))
    named = state.all_ships()
    if ship.symbol not in named or any(context.leases.get(ship_lease(other)) for other in named):
        return None
    return state


def _site(spec: dict[str, Any], ship: ShipInfo, context: JobContext, hauler: Hauler,
          time_value: float) -> SiteSpec | None:
    extractors = list(spec.get("extractors") or ([spec["extractor"]] if spec.get("extractor") else []))
    if not extractors:
        raise ValueError(f"a site needs an extractor: {spec}")
    mode = spec.get("mode") or _mode_of(context.idle_ships.get(extractors[0]))
    waypoint = spec.get("waypoint") or "auto"
    if waypoint == "auto":
        named = [*extractors, spec.get("store"), spec.get("surveyor")]
        waypoint = _best_site(context, ship.system, mode, hauler, time_value, _crafts(context, named, False))
        if waypoint is None and spec.get("drift"):  # none reachable by cruising: a far site, flown to by drifting
            waypoint = _best_site(context, ship.system, mode, hauler, time_value, _crafts(context, named, True))
    if waypoint is None:
        return None
    sale = str(spec.get("sale") or (HERE if spec.get("sell_here") else TRANSPORT)).lower()
    goods = {**{str(g).upper(): KEEP for g in spec.get("keep") or []},
             **{str(g).upper(): JETTISON for g in spec.get("jettison") or []}, **(spec.get("goods") or {})}
    backup = dict(spec.get("backup") or {})
    modes = {sale, *(str(m).lower() for m in [*goods.values(), *backup.values()])}
    sell_at = resolve_sell_at(context.reader, ship.system, waypoint, mode, context.now) if modes & {HERE, AUTO} else []
    check_return(None, context.reader, ship.system, waypoint, [context.idle_ships.get(x) for x in extractors], modes)
    return SiteSpec(waypoint=waypoint, mode=mode, extractors=extractors, store=spec.get("store"),
                    surveyor=spec.get("surveyor"), surveys=int(spec.get("surveys", DEFAULT_SURVEYS)),
                    prefer_goods=list(spec.get("prefer_goods") or []), goods=goods, backup=backup,
                    drift=bool(spec.get("drift", False)), want_store=bool(spec.get("want_store", True)),
                    min_value=spec.get("min_value"), sale=sale, sell_at=sell_at)


def _mode_of(extractor: ShipInfo | None) -> str:
    return SIPHON if extractor is not None and extractor_mounts(extractor.mounts, SIPHON) else MINE


def _crafts(context: JobContext, ships: list[str | None], drift: bool) -> list[Craft]:
    """The named ships the cache knows, for reachability (DRIFT counting with the site's `drift`)."""
    reader = context.reader
    cached = [reader.ship(x) for x in ships if x] if reader is not None and hasattr(reader, "ship") else []
    return [craft_of(c.value, drift) for c in cached if c is not None]


def _best_site(context: JobContext, system: str, mode: str, hauler: Hauler, time_value: float,
               crafts: list[Craft]) -> str | None:
    reader = context.reader
    if reader is None or not hasattr(reader, "surveys"):
        return None
    ranked = [r for r in rank_sites(reader, system, context.now, mode, hauler, time_value=time_value, crafts=crafts)
              if r.value_per_unit is not None and r.value_per_unit > 0 and r.reachable is not False]
    return ranked[0].waypoint if ranked else None


JOBS.register("extraction", extraction_job,
              "extraction sites: extractors mine or siphon, a parked store buffers, transports sell on the best "
              "sale route (params: sites [{extractor, mode, waypoint|auto, store, want_store, surveyor, surveys, "
              "prefer_goods, keep, drift, min_value, sale, goods, jettison, backup}], transports, transports_wanted, "
              "burn, time_value, max_trips, hauler_speed, hauler_capacity, min_value_share)",
              wants_context=True)


def survey_sites_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> SequenceState | None:
    """
    Survey the candidate mining sites once each with a surveyor: `waypoints` (default: `survey_candidates`, the
    cached asteroids within `max_distance` (default DEFAULT_MAX_DISTANCE) of a market with fewer than `per_site`
    (default 1) valid surveys, in a tour from the ship), `surveys` survey requests per site (default 1), `drift`
    (alias `one_way`; default true: far sites are flown to keeping only the fuel to DRIFT out). Of the
    default candidates only those the surveyor can reach and leave (`within_reach`) are toured, the ones it cruises to
    first, those only a drift reaches (with `one_way`) after them; explicit `waypoints` are taken as given. Declines
    ships without a surveyor, without a cache, or with no candidate left. `share` [i, n]: every n-th from the i-th.
    """
    reader = context.reader
    if not ship.can_survey or reader is None or not hasattr(reader, "survey_count"):
        return None
    drift = params.get("drift", params.get("one_way"))
    surveys, one_way = int(params.get("surveys", 1)), True if drift is None else bool(drift)
    skip = set(context.refused.get("survey_sites", []))  # refused for good before: not tried again
    candidates = [w for w in survey_candidates(
        reader, ship.system, context.now, ship.waypoint, float(params.get("max_distance", DEFAULT_MAX_DISTANCE)),
        int(params.get("per_site", 1))) if w not in skip]
    waypoints = list(params.get("waypoints") or within_reach(reader, ship.system, ship.symbol, candidates, one_way))
    if params.get("share"):
        index, count = params["share"]  # n surveyors split the tour
        waypoints = waypoints[index::count] or waypoints
    if not waypoints:
        return None
    return SequenceState(ship=ship.symbol, steps=[SurveyState(ship=ship.symbol, waypoint=w, max_surveys=surveys,
                                                              one_way=one_way) for w in waypoints])


JOBS.register("survey_sites", survey_sites_job, "survey candidate mining sites once each, to rank them (params: "
              "waypoints, max_distance, per_site, surveys, drift, share)", wants_context=True)
