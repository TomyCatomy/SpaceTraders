"""Where the extraction may go: the sites its ships can reach and leave again, best first (HQ's site ranks and flight
times).
A site farther than `site_flight_max` of flight (all hops) from its nearest fuel station, for a ship that would work
it, is not used, nor one the ship cannot get to from where it is within `site_relocation_max` (once). Sites with a
close fuel station are preferred."""
from dataclasses import dataclass, field
from typing import Sequence

from scripts.startup.api import FlightTime, HqClient, SiteRank
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import MINERS, SIPHONS, SURVEYORS

MINE, SIPHON = "MINE", "SIPHON"  # the extraction modes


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
    station: dict[str, int] = field(default_factory=dict)  # site -> the longest crew flight from its fuel station

    def within(self, waypoint: str, ships: Sequence[str] | None = None) -> bool:
        """Whether each of `ships` (default: `crew`) is in range of `waypoint`."""
        return not set(self.far.get(waypoint, ())) & set(self.crew if ships is None else ships)


async def site_views(hq: HqClient, system: str, cfg: StartupConfig, crews: dict[str, list[str]],
                     surveyors: Sequence[str] = ()) -> dict[str, SiteView]:
    """Per mode (MINE, SIPHON) the view for the ships that would run there (`crews`: mode -> ships); `surveyors`:
    all of them, each timed for the mining sites."""
    views = {}
    for mode, ships in crews.items():
        view = await _view(hq, system, mode, ships, cfg.extraction_drift)
        others = [s for s in surveyors[:cfg.surveyors] if mode == MINE and s not in ships]
        view.crew = tuple(ships)
        times = await _times(hq, system, view.reachable, [*ships, *others])
        view.far = {w: tuple(t.ship for t in times if t.site == w and _too_far(t, cfg)) for w in view.reachable}
        view.station = {w: max(t.from_station for t in times if t.site == w and t.from_station is not None)
                        for w in view.reachable if any(t.site == w and t.from_station is not None for t in times)}
        views[mode] = view
    return views


async def _view(hq: HqClient, system: str, mode: str, ships: list[str], drift: bool) -> SiteView:
    plain = await hq.extraction_sites(system, mode, ships)
    view = SiteView(known=[r.waypoint for r in plain])
    view.choices = [_choice(r, False) for r in plain if _usable(r) and r.reachable is not False]
    view.reachable = [r.waypoint for r in plain if r.reachable is not False]
    if drift and ships:  # none of them cached: every site is in `reachable` already, so nothing is added
        far = await hq.extraction_sites(system, mode, ships, drift=True)
        view.choices += [_choice(r, True) for r in far if _usable(r) and r.waypoint not in view.reachable
                         and r.reachable is not False]
        view.reachable += [r.waypoint for r in far if r.reachable is not False and r.waypoint not in view.reachable]
    return view


async def _times(hq: HqClient, system: str, sites: list[str], ships: list[str]) -> list[FlightTime]:
    """Each cached ship's flights for each site (a ship the cache does not know is not judged)."""
    return await hq.flight_times(system, ships, sites) if ships and sites else []


def _too_far(t: FlightTime, cfg: StartupConfig) -> bool:
    """Too long a flight from the site's fuel station, or to get to the station or the site from where it is."""
    approach = min((s for s in (t.seconds, t.to_station) if s is not None), default=None)
    return (t.from_station is None or t.from_station > cfg.site_flight_max
            or approach is None or approach > max(cfg.site_flight_max, cfg.site_relocation_max))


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
CLOSE_BAND = 600  # s: sites whose fuel stations are within the same band are equally close
REFUSALS = 2  # starts naming a site that were refused before the next best site is tried


def usable_choice(view: SiteView | None, refused: dict[str, int], wanted: Sequence[str] = (),
                  ships: Sequence[str] | None = None) -> SiteChoice | None:
    """The best choice of `view` that fewer than REFUSALS starts named in vain and every one of `ships` (default: the
    view's crew) is in range of: the one yielding most of the `wanted` goods (the plan's inputs), then the one closest
    to a fuel station (in bands of 10 minutes), then the view's own order (cruising before drifting, best value
    first)."""
    open_ = [c for c in (view.choices if view else [])
             if refused.get(c.waypoint, 0) < REFUSALS and view.within(c.waypoint, ships)]
    return max(open_, key=lambda c: (hits(c, wanted), -_closeness(view.station.get(c.waypoint))), default=None)


def hits(choice: SiteChoice, wanted: Sequence[str]) -> int:
    return len(set(choice.goods) & set(wanted))


def _closeness(seconds: int | None) -> int:
    return 0 if seconds is None else seconds // CLOSE_BAND
