"""Calculations over the cache that need the game's rules: flight times, the scout plan, a ship's survey tour."""
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from actors.extraction import (
    approach_station,
    craft_of,
    flight_seconds,
    fuel_stations,
    station_seconds,
    survey_blocker,
)
from actors.jobs import JobContext
from actors.scout.assign import _is_marketplace
from actors.scout.plan import probes_for
from actors.scout.worth import has_route, worth_coords
from actors.trade import cached_coords
from hq.deps import Cache, Services
from hq.errors import HQError

router = APIRouter(tags=["cache"])


class FlightTime(BaseModel):
    ship: str
    site: str
    origin: str  # where the ship is, or is flying to
    seconds: int | None  # from `origin` with its fuel now, refuelling on the way; None: unknown or out of reach
    from_station: int | None  # from the site's nearest fuel station; None: the ship cannot get there and away
    to_station: int | None  # from `origin` to that station


class ScoutPlan(BaseModel):
    markets: int
    probes: int
    rotation_seconds: float  # the longest rotation with that many probes


class SurveyTour(BaseModel):
    takes: bool  # the survey_sites job would give this ship a tour now
    reason: str | None = None  # why it would not


@router.get("/systems/{system}/flight-times", response_model=list[FlightTime])
def flight_times(cache: Cache, system: str, ship: Annotated[list[str], Query()],
                 site: Annotated[list[str], Query()], drift: bool = False) -> list[FlightTime]:
    """The flight of each cached `ship` to each `site` (ships never read are left out). `drift`: the ship may arrive
    with only the fuel to DRIFT out."""
    ships = [c.value for c in (cache.ship(s) for s in ship) if c is not None]
    coords, stations = cached_coords(cache, system), fuel_stations(cache, system)
    return [_flight_time(coords, stations, s, w, drift) for w in site for s in ships]


def _flight_time(coords: dict, stations: list[str], ship: Any, site: str, drift: bool) -> FlightTime:
    origin, craft = ship.nav.route.destination.symbol, craft_of(ship, drift)
    station = approach_station(coords, stations, site)

    def flight(to: str | None) -> int | None:
        return flight_seconds(coords, stations, origin, to, craft, ship.fuel.current) if to else None

    return FlightTime(ship=ship.symbol, site=site, origin=origin, seconds=flight(site), to_station=flight(station),
                      from_station=station_seconds(coords, stations, site, craft_of(ship, True)))


@router.get("/systems/{system}/scout-plan", response_model=ScoutPlan)
def scout_plan(cache: Cache, system: str, refresh: Annotated[float, Query(gt=0)],
               floor: Annotated[int, Query(ge=0)] = 1, ceiling: Annotated[int, Query(ge=0)] = 20) -> ScoutPlan:
    """The fewest scout probes (from `floor` to `ceiling`) that re-read every cached marketplace of `system` worth
    re-reading (`actors/scout/worth.py`: not the fuel-only ones; 0 probes if all are, `floor` if nothing can be
    traded inside it) within `refresh` seconds."""
    cached = cache.waypoints(system)
    waypoints = cached.value if cached else []
    coords = worth_coords(cache, waypoints)
    if coords and not has_route(cache, [w.symbol for w in waypoints if _is_marketplace(w)]):
        ceiling = floor
    probes, longest = probes_for(coords, refresh, floor, ceiling)
    return ScoutPlan(markets=len(coords), probes=probes, rotation_seconds=longest)


@router.get("/fleet/ships/{ship}/survey-tour", response_model=SurveyTour)
async def survey_tour(hq: Services, cache: Cache, ship: str, drift: bool = True,
                within: Annotated[float | None, Query(ge=0)] = None, near: str | None = None,
               relocation: Annotated[float | None, Query(ge=0)] = None) -> SurveyTour:
    """Whether the `survey_sites` job (params `drift`, `within`, `near`, `relocation`) would take the ship now,
    without starting
    anything. Sites refused for good before are skipped."""
    state = hq.dispatcher.scan_state()
    info = state.ships.get(ship)
    if info is None:
        raise HQError(404, f"no ship {ship} in the dispatcher's last scan", "unknown_ship")
    params: dict[str, Any] = {"drift": drift, "within": within, "near": near, "relocation": relocation}
    context = JobContext(now=hq.clock.now(), cache=SimpleNamespace(reader=cache), refused=state.refused)
    reason = survey_blocker(info, {k: v for k, v in params.items() if v is not None}, context)
    return SurveyTour(takes=reason is None, reason=reason)
