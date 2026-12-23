"""Views for choosing extraction sites and ships: waypoints by type, surveys, site rankings, earnings per hour."""
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from actors.extraction import (
    DEFAULT_MAX_DISTANCE,
    DEFAULT_MIN_VALUE_SHARE,
    HAUL_TIME_VALUE,
    Hauler,
    SiteRank,
    craft_of,
    rank_sites,
    survey_candidates,
    with_earnings,
)
from hq.deps import Cache, Services

router = APIRouter()


class WaypointView(BaseModel):
    symbol: str
    type: str
    x: int
    y: int
    traits: list[str]
    under_construction: bool | None  # None: the game did not say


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
def waypoints(cache: Cache, system: str, type: str | None = None, trait: str | None = None) -> list[WaypointView]:
    """The cached waypoints of a system (complete list snapshot), optionally of one `type` (e.g. GAS_GIANT). With
    `trait` (e.g. SHIPYARD): every cached waypoint with it, even where the full list was never read."""
    if trait is None:
        cached = cache.waypoints(system)
        found = cached.value if cached else []
    else:
        found = cache.waypoints_with_trait(system, trait)
    return [WaypointView(symbol=w.symbol, type=w.type, x=w.x, y=w.y, traits=[t.symbol for t in w.traits or []],
                         under_construction=w.isUnderConstruction)
            for w in found if type is None or w.type == type]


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
                     yield_units: Annotated[int | None, Query(gt=0)] = None,
                     time_value: Annotated[float, Query(ge=0)] = HAUL_TIME_VALUE,
                     ships: Annotated[list[str] | None, Query()] = None,
                     drift: Annotated[list[str] | None, Query()] = None, extractor: str | None = None,
                     cooldown: Annotated[float | None, Query(gt=0)] = None,
                     min_value_share: Annotated[float, Query(ge=0, le=1)] = DEFAULT_MIN_VALUE_SHARE,
                     type: str | None = None, has_surveys: bool | None = None,
                     order: Literal["earnings", "value"] = "earnings",
                     offset: Annotated[int, Query(ge=0)] = 0,
                     limit: Annotated[int | None, Query(gt=0)] = None) -> list[SiteRank]:
    """Asteroids (`mode` MINE, by their valid surveys) or gas giants (SIPHON) ranked by expected net value per unit
    and per extraction of `yield_units`, net of hauling to the best market with a transport of `speed` and
    `capacity` whose time is worth `time_value` credits/s. Unsurveyed asteroids come last (run `survey_sites`).
    With `ships` (repeat the parameter; cached ships), each site shows per ship how it gets there and away (`access`:
    CRUISE, CARGO_FUEL with the FUEL units kept in the hold, DRIFT one way, or null: out of reach) and the trip's
    seconds from the nearest fuel station; sites some ship cannot reach come last (DRIFT counts as reaching a site
    only for the ships also listed in `drift`, e.g. a surveyor parked there).
    Sorted by `credits_per_hour`: one extractor's expected net credits per hour there (actors/extraction/earnings.py),
    with goods worth less than `min_value_share` x the site's best jettisoned; units per extraction from `yield_units`,
    else the cached `extractor`'s mounts (strength + 1 each), else 4; `cooldown` seconds, else the extractor's last
    cached cooldown, else 70. `value_per_extraction` uses `yield_units` (default 10). `market_here`: a market at the
    site's coordinates listing a good it yields; `sell_here_markets`: those within SELL_HERE_DISTANCE (10), where a
    site selling `here` would sell at. Filters: `type` (the waypoint type, e.g. ENGINEERED_ASTEROID), `has_surveys`
    (true: with a valid survey, false: without); `order=value`: by value per extraction instead (no earnings
    columns); then `offset` and `limit` page the ranking."""
    cached = [cache.ship(symbol) for symbol in ships or []]
    crafts = [craft_of(c.value, c.value.symbol in (drift or [])) for c in cached if c is not None]
    now, picked = hq.clock.now(), cache.ship(extractor) if extractor else None
    ranks = rank_sites(cache, system, now, mode.upper(), Hauler(speed, capacity), yield_units or 10, time_value,
                       crafts)
    ranked = ranks if order == "value" else with_earnings(cache, ranks, now, min_value_share, yield_units, cooldown,
                                                          picked.value if picked is not None else None)
    kept = [r for r in ranked if (type is None or r.type == type.upper())
            and (has_surveys is None or (r.surveys > 0) == has_surveys)]
    return kept[offset:] if limit is None else kept[offset:offset + limit]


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
