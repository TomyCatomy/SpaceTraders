"""Views for choosing extraction sites and ships: waypoints by type, surveys, site rankings, earnings per hour."""
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from actors.extraction import DEFAULT_MAX_DISTANCE, HAUL_TIME_VALUE, Hauler, SiteRank, rank_sites, survey_candidates
from hq.deps import Cache, Services

router = APIRouter()


class WaypointView(BaseModel):
    symbol: str
    type: str
    x: int
    y: int
    traits: list[str]


class SurveyItem(BaseModel):
    signature: str
    waypoint: str
    size: str
    expiration: datetime
    deposits: list[str]


class ShipRate(BaseModel):
    """A ship's credits over the window: net and per hour (over the window, else since its first ledger entry)."""
    ship: str | None
    earned: int
    spent: int
    net: int
    hours: float
    net_per_hour: float


@router.get("/systems/{system}/waypoints", response_model=list[WaypointView], tags=["cache"])
def waypoints(cache: Cache, system: str, type: str | None = None) -> list[WaypointView]:
    """The cached waypoints of a system (complete list snapshot), optionally of one `type` (e.g. GAS_GIANT)."""
    cached = cache.waypoints(system)
    return [WaypointView(symbol=w.symbol, type=w.type, x=w.x, y=w.y, traits=[t.symbol for t in w.traits or []])
            for w in (cached.value if cached else []) if type is None or w.type == type]


@router.get("/surveys", response_model=list[SurveyItem], tags=["cache"])
def surveys(hq: Services, cache: Cache, waypoint: str | None = None, system: str | None = None,
            good: str | None = None) -> list[SurveyItem]:
    """Cached surveys still valid now (best first for `good`)."""
    return [SurveyItem(signature=v.signature, waypoint=v.waypoint, size=v.size, expiration=v.expiration,
                       deposits=v.deposits)
            for v in cache.surveys(waypoint=waypoint, system=system, good=good, valid_at=hq.clock.now())]


@router.get("/systems/{system}/extraction-sites", response_model=list[SiteRank], tags=["cache"])
def extraction_sites(hq: Services, cache: Cache, system: str, mode: str = "MINE",
                     speed: Annotated[int, Query(gt=0)] = 15, capacity: Annotated[int, Query(gt=0)] = 40,
                     yield_units: Annotated[int, Query(gt=0)] = 10,
                     time_value: Annotated[float, Query(ge=0)] = HAUL_TIME_VALUE) -> list[SiteRank]:
    """Asteroids (`mode` MINE, by their valid surveys) or gas giants (SIPHON) ranked by expected net value per unit
    and per extraction of `yield_units`, net of hauling to the best market with a transport of `speed` and
    `capacity` whose time is worth `time_value` credits/s. Unsurveyed asteroids come last (run `survey_sites`)."""
    return rank_sites(cache, system, hq.clock.now(), mode.upper(), Hauler(speed, capacity), yield_units, time_value)


@router.get("/systems/{system}/survey-candidates", response_model=list[str], tags=["cache"])
def candidates(hq: Services, cache: Cache, system: str, start: str | None = None,
               max_distance: Annotated[float, Query(gt=0)] = DEFAULT_MAX_DISTANCE,
               per_site: Annotated[int, Query(gt=0)] = 1) -> list[str]:
    """The asteroids the `survey_sites` job would survey, in tour order from `start`."""
    return survey_candidates(cache, system, hq.clock.now(), start, max_distance, per_site)


@router.get("/earnings/rates", response_model=list[ShipRate], tags=["cache"])
def rates(hq: Services, cache: Cache,
          hours: Annotated[float | None, Query(gt=0, description="default: all time")] = None) -> list[ShipRate]:
    """Credits per hour per ship, best first: the input for buying ships by their ratio of earnings to price."""
    now = hq.clock.now()
    since = None if hours is None else now - timedelta(hours=hours)
    first = _first_entries(cache, since)
    out = []
    for b in cache.earnings(since).by_ship:
        span = hours if hours is not None else max((now - first.get(b.key, now)).total_seconds() / 3600, 1 / 60)
        out.append(ShipRate(ship=b.key, earned=b.earned, spent=b.spent, net=b.net, hours=round(span, 3),
                            net_per_hour=round(b.net / span, 1)))
    return sorted(out, key=lambda r: -r.net_per_hour)


def _first_entries(cache, since: datetime | None) -> dict[str | None, datetime]:
    """Each ship's first ledger entry in the window."""
    first: dict[str | None, datetime] = {}
    for entry in cache.ledger(since, limit=None):
        first[entry.ship] = min(first.get(entry.ship, entry.at), entry.at)
    return first
