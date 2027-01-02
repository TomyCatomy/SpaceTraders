"""Cached game data whole, as the game returned it: ships in full, ship type specs, contracts, a system's prices."""
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from actors.supply.impact import price_now
from hq.deps import Cache, Services
from hq.errors import HQError
from hq.schemas import GoodPriceView
from models.contracts.contract import Contract
from models.fleet.ship import Ship
from models.systems.shipyard import ShipyardShip

router = APIRouter(tags=["cache"])


class ShipDetail(BaseModel):
    ship: Ship
    fetched_at: datetime


class ContractDetail(BaseModel):
    contract: Contract
    fetched_at: datetime


class PriceNow(BaseModel):
    market: str
    good: str
    price: float
    seen_at: datetime  # when the market price it starts from was read
    trade_volume: int


@router.get("/fleet/details", response_model=list[ShipDetail])
def ship_details(cache: Cache, ship: Annotated[list[str] | None, Query()] = None) -> list[ShipDetail]:
    """The cached ships in full (engine, modules, mounts, nav route, cooldown, cargo items): those named with `ship`
    (repeat it; ones never read are left out), else all of them."""
    cached = cache.ships() if ship is None else [c for s in ship if (c := cache.ship(s)) is not None]
    return [ShipDetail(ship=c.value, fetched_at=c.fetched_at) for c in cached]


@router.get("/ship-types/specs", response_model=dict[str, ShipyardShip])
def ship_specs(cache: Cache, system: str | None = None) -> dict[str, ShipyardShip]:
    """What a ship of each type comes with, from the latest priced read of any cached shipyard (of `system`)."""
    return cache.ship_specs(system)


@router.get("/contracts", response_model=list[ContractDetail])
def contracts(cache: Cache) -> list[ContractDetail]:
    """Every cached contract, by id (ones never read may exist)."""
    return [ContractDetail(contract=c.value, fetched_at=c.fetched_at) for c in cache.contracts()]


@router.get("/systems/{system}/prices", response_model=list[GoodPriceView])
def system_prices(hq: Services, cache: Cache, system: str,
                  max_age_seconds: Annotated[float | None, Query(gt=0)] = None) -> list[GoodPriceView]:
    """Every known price of every good in `system`, by market then good."""
    since = None if max_age_seconds is None else hq.clock.now() - timedelta(seconds=max_age_seconds)
    return [GoodPriceView(**asdict(p)) for p in cache.system_prices(system, since)]


@router.get("/goods/{good}/price-now", response_model=PriceNow)
def current_price(cache: Cache, good: str, market: str,
                  step: Annotated[float, Query(ge=0, description="price rise per full lot bought")]) -> PriceNow:
    """The estimated purchase price of `good` at `market` now: the last read price, lifted by our own purchase there
    when that is what it shows. 404 `not_cached` if the price was never read."""
    points = cache.price_history(market, good, limit=1)
    if not points:
        raise HQError(404, f"no price of {good} at {market} was ever read", "not_cached")
    last = points[-1]
    price = price_now(cache, market, good, last.purchase_price, last.at, step, last.trade_volume, last.at)
    return PriceNow(market=market, good=good, price=price, seen_at=last.at, trade_volume=last.trade_volume)
