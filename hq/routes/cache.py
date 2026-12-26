"""Read-only views of the cache: our agent, markets, the prices of a good, and the ledger of credits."""
from dataclasses import asdict
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from hq.deps import Cache, Services
from hq.errors import HQError
from hq.schemas import (
    AgentView,
    GoodPrices,
    GoodPriceView,
    MarketView,
)
from runtime.cache import Earnings

router = APIRouter()


@router.get("/agent", response_model=AgentView, tags=["cache"])
def get_agent(hq: Services, cache: Cache) -> AgentView:
    """Our agent as last read (at startup, or by a fetch_agent actor)."""
    cached = cache.agent(hq.agent_symbol)
    if cached is None:
        raise HQError(404, "agent not cached yet", "not_cached")
    return AgentView(agent=cached.value, fetched_at=cached.fetched_at)


@router.get("/systems/{system}/markets", response_model=list[MarketView], tags=["cache"])
def system_markets(cache: Cache, system: str) -> list[MarketView]:
    """Every cached market of a system ([] if none is cached)."""
    views = (cache.market(symbol) for symbol in cache.markets(system))
    return [MarketView(symbol=v.market.symbol, market=v.market, fetched_at=v.fetched_at, prices_at=v.prices_at)
            for v in views if v is not None]


@router.get("/markets", response_model=list[MarketView], tags=["cache"])
def search_markets(cache: Cache, good: str, system: str | None = None,
                   listing: Literal["IMPORT", "EXPORT", "EXCHANGE"] | None = None) -> list[MarketView]:
    """Every cached market (of `system`, else of every cached system) that lists `good` (as `listing`, else any)."""
    views = (cache.market(symbol) for symbol in cache.markets_trading(good, system, listing))
    return [MarketView(symbol=v.market.symbol, market=v.market, fetched_at=v.fetched_at, prices_at=v.prices_at)
            for v in views if v is not None]


@router.get("/markets/{waypoint}", response_model=MarketView, tags=["cache"])
def get_market(cache: Cache, waypoint: str) -> MarketView:
    """A cached market, with the last known trade goods."""
    view = cache.market(waypoint)
    if view is None:
        raise HQError(404, f"market {waypoint} not cached", "not_cached")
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


def _since(hq: Services, hours: float | None):
    return None if hours is None else hq.clock.now() - timedelta(hours=hours)
