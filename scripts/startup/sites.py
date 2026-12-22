"""Where the extraction may go: the sites its ships can reach and leave again, best first (read from the cache)."""
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Sequence

from actors.extract import MINE, SIPHON
from actors.extraction import SiteRank, craft_of, flight_seconds, fuel_stations, rank_sites
from actors.trade import cached_coords
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import MINERS, SIPHONS, SURVEYORS


@dataclass(frozen=True)
class SiteChoice:
    waypoint: str
    drift: bool  # only a one-way DRIFT trip gets some ship there
    goods: tuple[str, ...] = ()  # what the site is known to yield (its surveys' deposits)
    seconds: int | None = None  # the slowest of the mode's ships' flight there from where it is (None: unknown)
    far: bool = False  # that is over `site_flight_max`


@dataclass
class SiteView:
    """`choices`: the usable sites, best first (reachable by cruising before those that need drift; mining sites need
    a valid survey). `reachable`: every site of the mode some ship set could get to, surveyed or not."""
    choices: list[SiteChoice] = field(default_factory=list)
    reachable: list[str] = field(default_factory=list)
    known: list[str] = field(default_factory=list)  # every site of the mode in the cache


def site_views(reader: Any, system: str, now: datetime, cfg: StartupConfig,
               crews: dict[str, list[str]],
               surveyors: Sequence[str] = ()) -> dict[str, SiteView]:
    """Per mode (MINE, SIPHON) the view for the ships that would run there (`crews`: mode -> ships)."""
    return {mode: _timed(_view(reader, system, now, mode, ships, cfg.extraction_drift), reader, system,
                         [s for s in ships if s not in surveyors], cfg) for mode, ships in crews.items()}


def _view(reader: Any, system: str, now: datetime, mode: str, ships: list[str], drift: bool) -> SiteView:
    cached = [c for c in (reader.ship(s) for s in ships) if c is not None]
    plain = rank_sites(reader, system, now, mode, crafts=[craft_of(c.value) for c in cached])
    view = SiteView(known=[r.waypoint for r in plain])
    view.choices = [_choice(r, False) for r in plain if _usable(r) and r.reachable is not False]
    view.reachable = [r.waypoint for r in plain if r.reachable is not False]
    if drift and cached:
        far = rank_sites(reader, system, now, mode, crafts=[craft_of(c.value, True) for c in cached])
        view.choices += [_choice(r, True) for r in far if _usable(r) and r.waypoint not in view.reachable
                         and r.reachable is not False]
        view.reachable += [r.waypoint for r in far if r.reachable is not False and r.waypoint not in view.reachable]
    return view


def _timed(view: SiteView, reader: Any, system: str, ships: list[str], cfg: StartupConfig) -> SiteView:
    """`view` with each choice's flight time for the extractors."""
    cached = [c.value for c in (reader.ship(s) for s in ships) if c is not None]
    if not cached:
        return view
    coords, stations = cached_coords(reader, system), fuel_stations(reader, system)
    view.choices = [_with_time(c, coords, stations, cached, cfg) for c in view.choices]
    return view


def _with_time(choice: SiteChoice, coords: dict, stations: list[str], ships: list, cfg: StartupConfig) -> SiteChoice:
    times = [flight_seconds(coords, stations, s.nav.route.destination.symbol, choice.waypoint,
                            craft_of(s, choice.drift), s.fuel.current) for s in ships]
    seconds = max((t for t in times if t is not None), default=None)
    return replace(choice, seconds=seconds, far=seconds is not None and seconds > cfg.site_flight_max)


def _choice(rank: SiteRank, drift: bool) -> SiteChoice:
    return SiteChoice(rank.waypoint, drift, tuple(rank.found))


def _usable(rank: SiteRank) -> bool:
    return rank.value_per_unit is not None and rank.value_per_unit > 0


def crews_of(obs_classes: dict[str, list[str]], cfg: StartupConfig) -> dict[str, list[str]]:
    """The ships whose tanks decide where each mode may run: the drones and the mining site's surveyor (the stores
    and transports are shuttles with tanks for any site)."""
    return {MINE: obs_classes.get(MINERS, [])[:cfg.miners] + obs_classes.get(SURVEYORS, [])[:1],
            SIPHON: obs_classes.get(SIPHONS, [])[:cfg.siphons]}


LABELS = {MINE: "mining", SIPHON: "gas giant"}
REFUSALS = 2  # starts naming a site that were refused before the next best site is tried


def usable_choice(view: SiteView | None, refused: dict[str, int], wanted: Sequence[str] = ()) -> SiteChoice | None:
    """The best choice of `view` that fewer than REFUSALS starts named in vain: one the extractors reach within
    `site_flight_max` before any farther one (farther ones quickest first), then the one yielding most of the `wanted`
    goods (the plan's inputs), then the view's own order (cruising before drifting, best value first)."""
    open_ = [c for c in (view.choices if view else []) if refused.get(c.waypoint, 0) < REFUSALS]
    return min(open_, key=lambda c: (c.far, c.seconds if c.far else 0, -hits(c, wanted)), default=None)


def hits(choice: SiteChoice, wanted: Sequence[str]) -> int:
    return len(set(choice.goods) & set(wanted))
