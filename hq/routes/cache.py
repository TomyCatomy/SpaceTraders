"""Read-only views of the cache: our agent, markets, the prices of a good, and the ledger of credits."""
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from hq.deps import Cache, Services
from hq.schemas import (
    AgentView,
    GoodPrices,
    GoodPriceView,
    MarketView,
)
from runtime.cache import GROUP_KEYS, Earnings, LedgerEntry, LedgerGroups, PricePoint

router = APIRouter()


@router.get("/agent", response_model=AgentView, tags=["cache"])
def get_agent(hq: Services, cache: Cache) -> AgentView:
    """Our agent as last read (at startup, or by a fetch_agent actor)."""
    cached = cache.agent(hq.agent_symbol)
    if cached is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "agent not cached yet")
    return AgentView(agent=cached.value, fetched_at=cached.fetched_at)


@router.get("/systems/{system}/markets", response_model=list[MarketView], tags=["cache"])
def system_markets(cache: Cache, system: str) -> list[MarketView]:
    """Every cached market of a system ([] if none is cached)."""
    views = (cache.market(symbol) for symbol in cache.markets(system))
    return [MarketView(symbol=v.market.symbol, market=v.market, fetched_at=v.fetched_at, prices_at=v.prices_at)
            for v in views if v is not None]


@router.get("/markets/{waypoint}", response_model=MarketView, tags=["cache"])
def get_market(cache: Cache, waypoint: str) -> MarketView:
    """A cached market, with the last known trade goods."""
    view = cache.market(waypoint)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"market {waypoint} not cached")
    return MarketView(symbol=waypoint, market=view.market, fetched_at=view.fetched_at, prices_at=view.prices_at)


@router.get("/goods/{good}/prices", response_model=GoodPrices, tags=["cache"])
def good_prices(hq: Services, cache: Cache, good: str, system: str | None = None,
                max_age_seconds: Annotated[float | None, Query(gt=0)] = None) -> GoodPrices:
    """
    Known prices of a good (optionally in `system`, seen at most `max_age_seconds` ago): where to buy (cheapest
    first, `CacheReader.cheapest`) and where to sell (highest first, `CacheReader.best_sale`).
    """
    since = None if max_age_seconds is None else hq.clock.now() - timedelta(seconds=max_age_seconds)
    return GoodPrices(good=good,
                      buy=[GoodPriceView(**asdict(p)) for p in cache.cheapest(good, system, since)],
                      sell=[GoodPriceView(**asdict(p)) for p in cache.best_sale(good, system, since)])


Hours = Annotated[float | None, Query(gt=0, description="only the last this many hours (default: all time)")]


@router.get("/earnings", response_model=Earnings, tags=["cache"])
def get_earnings(hq: Services, cache: Cache, hours: Hours = None) -> Earnings:
    """Credits earned and spent, in total and per ship, per actor (the job or pool its ship worked for) and per kind
    of movement, from the ledger that write-back keeps."""
    return cache.earnings(_since(hq, hours))


@router.get("/ledger", response_model=list[LedgerEntry] | LedgerGroups, tags=["cache"])
def get_ledger(hq: Services, cache: Cache, hours: Hours = None, limit: Annotated[int, Query(gt=0, le=5000)] = 200,
               since: Annotated[datetime | None, Query(description="from this time on (with `group`)")] = None,
               until: Annotated[datetime | None, Query(description="before this time (with `group`)")] = None,
               group: Annotated[list[str] | None, Query(description=f"sum per these keys: {', '.join(GROUP_KEYS)}")]
               = None) -> list[LedgerEntry] | LedgerGroups:
    """Credit movements, newest first. With `group` (one or more keys; repeat the parameter) instead rows of
    {keys, count, units, income, spending, net}, highest net first, and a `total`; `since`/`until` bound them."""
    if not group:
        return cache.ledger(_since(hq, hours), limit)
    bad = [key for key in group if key not in GROUP_KEYS]
    if bad:
        raise HTTPException(422, f"unknown group {bad}; use {list(GROUP_KEYS)}")
    return cache.ledger_groups(list(dict.fromkeys(group)), since or _since(hq, hours), until)


@router.get("/price-history", response_model=list[PricePoint], tags=["cache"])
def price_history(hq: Services, cache: Cache, market: str | None = None, good: str | None = None,
                  system: str | None = None, hours: Hours = None,
                  limit: Annotated[int, Query(gt=0, le=20000)] = 1000) -> list[PricePoint]:
    """Every priced market read kept (one point per good and read), oldest first: how prices move and recover."""
    return cache.price_history(market, good, system, _since(hq, hours), limit)


def _since(hq: Services, hours: float | None):
    return None if hours is None else hq.clock.now() - timedelta(hours=hours)
