"""Read-only views of cached shipyards: what each sells, and where a ship type is cheapest."""
from dataclasses import asdict
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query

from hq.deps import Cache, Services
from hq.errors import HQError
from hq.schemas import ShipPriceView, ShipyardView

router = APIRouter(tags=["cache"])


@router.get("/systems/{system}/shipyards", response_model=list[ShipyardView])
def system_shipyards(cache: Cache, system: str) -> list[ShipyardView]:
    """Every cached shipyard of a system ([] if none is cached)."""
    return [_view(symbol, view) for symbol in cache.shipyards(system) if (view := cache.shipyard(symbol))]


@router.get("/shipyards/{waypoint}", response_model=ShipyardView)
def get_shipyard(cache: Cache, waypoint: str) -> ShipyardView:
    """A cached shipyard, with the last known ships for sale (prices and specs)."""
    view = cache.shipyard(waypoint)
    if view is None:
        raise HQError(404, f"shipyard {waypoint} not cached", "not_cached")
    return _view(waypoint, view)


@router.get("/ship-types/{ship_type}/prices", response_model=list[ShipPriceView])
def ship_type_prices(hq: Services, cache: Cache, ship_type: str, system: str | None = None,
                     max_age_seconds: Annotated[float | None, Query(gt=0)] = None) -> list[ShipPriceView]:
    """Known prices of a ship type (optionally in `system`, seen at most `max_age_seconds` ago): cheapest first."""
    since = None if max_age_seconds is None else hq.clock.now() - timedelta(seconds=max_age_seconds)
    return [ShipPriceView(**asdict(p)) for p in cache.ship_prices(ship_type, system, since)]


@router.get("/systems/{system}/ship-prices", response_model=list[ShipPriceView])
def system_ship_prices(cache: Cache, system: str) -> list[ShipPriceView]:
    """Every known ship price in `system`, all types, cheapest first."""
    return [ShipPriceView(**asdict(p)) for p in cache.ship_prices(None, system)]


def _view(symbol: str, view) -> ShipyardView:
    return ShipyardView(symbol=symbol, shipyard=view.shipyard, fetched_at=view.fetched_at, prices_at=view.prices_at)
