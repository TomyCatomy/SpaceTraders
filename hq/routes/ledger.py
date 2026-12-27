"""Read-only history views: credit movements (filtered, grouped), market price history and trade records."""
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Response

from hq.deps import Cache, Services
from hq.errors import HQError
from hq.ledger_query import LedgerFilter, entries, groups
from hq.price_summary import MarketReads, lowest_prices, market_reads
from runtime.cache import GROUP_KEYS, LedgerEntry, LedgerGroups, PricePoint, TradeRecord

router = APIRouter(tags=["cache"])
Hours = Annotated[float | None, Query(gt=0, description="only the last this many hours (default: all time)")]


@router.get("/ledger", response_model=list[LedgerEntry] | LedgerGroups)
def get_ledger(hq: Services, cache: Cache, response: Response, hours: Hours = None,
               limit: Annotated[int, Query(gt=0, le=5000)] = 200,
               since: Annotated[datetime | None, Query(description="from this time on")] = None,
               until: Annotated[datetime | None, Query(description="before this time")] = None,
               group: Annotated[list[str] | None, Query(description=f"sum per these keys: {', '.join(GROUP_KEYS)}")]
               = None, operation_id: Annotated[str | None, Query(description="the operation it was made for")]
               = None, ship: str | None = None, good: str | None = None,
               kind: Annotated[str | None, Query(description="PURCHASE, SELL, SHIP_PURCHASE, CONTRACT, JUMP, SCRAP")]
               = None, waypoint: str | None = None,
               actor_kind: Annotated[str | None, Query(description="the kind of actor that made it")] = None,
               offset: Annotated[int, Query(ge=0, description="skip this many of the newest rows (paging)")] = 0
               ) -> list[LedgerEntry] | LedgerGroups:
    """Credit movements, newest first, narrowed by `operation_id`, `ship`, `good`, `kind`, `waypoint`, `actor_kind`
    and the window (`since` / `until` / `hours`). When more than `limit` rows match, the header `X-Cut: true` says so:
    read the rest with `offset` (and `until` fixed, so new rows do not shift the pages). With `group` (one or more
    keys; repeat the parameter) instead rows of {keys, count, units, income, spending, net}, highest net first, and a
    `total`."""
    found = LedgerFilter(operation_id, ship, good, kind, since or _since(hq, hours), until, waypoint, actor_kind)
    if not group:
        rows = entries(cache, found, limit + 1, offset)
        response.headers["X-Cut"] = "true" if len(rows) > limit else "false"
        return rows[:limit]
    bad = [key for key in group if key not in GROUP_KEYS]
    if bad:
        raise HQError(422, f"unknown group {bad}; use {list(GROUP_KEYS)}", "bad_params")
    return groups(cache, list(dict.fromkeys(group)), found)


@router.get("/price-history", response_model=list[PricePoint])
def price_history(hq: Services, cache: Cache, market: str | None = None, good: str | None = None,
                  system: str | None = None, hours: Hours = None,
                  since: Annotated[datetime | None, Query(description="from this time on")] = None,
                  limit: Annotated[int, Query(gt=0, le=20000)] = 1000,
                  offset: Annotated[int, Query(ge=0, description="skip this many of the newest (paging)")] = 0
                  ) -> list[PricePoint]:
    """Every priced market read kept (one point per good and read), oldest first: how prices move and recover."""
    return cache.price_history(market, good, system, since or _since(hq, hours), limit, offset)


@router.get("/price-history/lows", response_model=dict[str, int])
def price_lows(cache: Cache, system: str, since: datetime) -> dict[str, int]:
    """Per good the lowest purchase price any read in `system` showed from `since` on."""
    return lowest_prices(cache.price_history(system=system, since=since, limit=None))


@router.get("/price-history/reads", response_model=list[MarketReads])
def price_reads(cache: Cache, system: str, since: datetime,
                last: Annotated[int, Query(gt=0, description="judge each market's last this many reads")]
                ) -> list[MarketReads]:
    """Per market of `system` how many reads it has from `since` on, their span and whether they show no change."""
    return market_reads(cache.price_history(system=system, since=since, limit=None), last)


@router.get("/trade-records", response_model=list[TradeRecord])
def trade_records(hq: Services, cache: Cache, response: Response, agent: str | None = None, ship: str | None = None,
                  system: str | None = None, hours: Hours = None,
                  since: Annotated[datetime | None, Query(description="traded from this time on")] = None,
                  limit: Annotated[int, Query(gt=0, le=20000)] = 500) -> list[TradeRecord]:
    """Every agent's transactions that market and shipyard reads have listed, newest first: who trades where. Only
    what our reads saw (a place lists its latest few). `X-Cut: true` says more than `limit` matched."""
    since = since or _since(hq, hours)
    if since is not None and since.tzinfo is None:
        raise HQError(422, "since needs a time zone (e.g. a trailing Z)", "bad_params")
    rows = cache.trade_records(agent, ship, system, since, limit + 1)
    response.headers["X-Cut"] = "true" if len(rows) > limit else "false"
    return rows[:limit]


def _since(hq: Services, hours: float | None):
    return None if hours is None else hq.clock.now() - timedelta(hours=hours)
