"""Where the extraction may go: the sites its ships can reach and leave again, best first (read from the cache).
A site farther than `site_flight_max` of flight (all hops) from a ship that would work it is not used."""
from dataclasses import dataclass, field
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


@dataclass
class SiteView:
    """`choices`: the usable sites, best first (reachable by cruising before those that need drift; mining sites need
    a valid survey). `reachable`: every site of the mode some ship set could get to, surveyed or not."""
    choices: list[SiteChoice] = field(default_factory=list)
    reachable: list[str] = field(default_factory=list)
    known: list[str] = field(default_factory=list)  # every site of the mode in the cache
    crew: tuple[str, ...] = ()  # the ships that would work a site: the extractors and, mining, the first surveyor
    far: dict[str, tuple[str, ...]] = field(default_factory=dict)  # site -> ships too long a flight from it

    def within(self, waypoint: str, ships: Sequence[str] | None = None) -> bool:
        """Whether each of `ships` (default: `crew`) flies to `waypoint` within `site_flight_max`."""
        return not set(self.far.get(waypoint, ())) & set(self.crew if ships is None else ships)


def site_views(reader: Any, system: str, now: datetime, cfg: StartupConfig,
               crews: dict[str, list[str]],
               surveyors: Sequence[str] = ()) -> dict[str, SiteView]:
    """Per mode (MINE, SIPHON) the view for the ships that would run there (`crews`: mode -> ships); `surveyors`:
    all of them, each timed for the mining sites."""
    views = {}
    for mode, ships in crews.items():
        view = _view(reader, system, now, mode, ships, cfg.extraction_drift)
        others = [s for s in surveyors[:cfg.surveyors] if mode == MINE and s not in ships]
        view.crew = tuple(ships)
        view.far = _far(reader, system, view.reachable, [*ships, *others], cfg.site_flight_max)
        views[mode] = view
    return views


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


def _far(reader: Any, system: str, sites: list[str], ships: list[str], limit: int) -> dict[str, tuple[str, ...]]:
    """site -> the `ships` whose flight there from where they are takes over `limit` seconds or cannot be planned (a
    ship the cache does not know is not judged)."""
    cached = [c.value for c in (reader.ship(s) for s in ships) if c is not None]
    coords, stations = cached_coords(reader, system), fuel_stations(reader, system)

    def too_far(ship: Any, site: str) -> bool:
        seconds = flight_seconds(coords, stations, ship.nav.route.destination.symbol, site, craft_of(ship),
                                 ship.fuel.current)
        return seconds is None or seconds > limit

    return {site: tuple(s.symbol for s in cached if too_far(s, site)) for site in sites}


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


def usable_choice(view: SiteView | None, refused: dict[str, int], wanted: Sequence[str] = (),
                  ships: Sequence[str] | None = None) -> SiteChoice | None:
    """The best choice of `view` that fewer than REFUSALS starts named in vain and every one of `ships` (default: the
    view's crew) reaches within `site_flight_max`: the one yielding most of the `wanted` goods (the plan's inputs),
    then the view's own order (cruising before drifting, best value first)."""
    open_ = [c for c in (view.choices if view else [])
             if refused.get(c.waypoint, 0) < REFUSALS and view.within(c.waypoint, ships)]
    return max(open_, key=lambda c: hits(c, wanted), default=None)


def hits(choice: SiteChoice, wanted: Sequence[str]) -> int:
    return len(set(choice.goods) & set(wanted))
