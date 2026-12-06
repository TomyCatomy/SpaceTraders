from typing import List, Tuple

from client.httpx_wrapping.internal_client import InternalClient
from models.fleet.actions import NavigateReq, NavigateResponse, NavResponse, RefuelReq, RefuelResponse
from models.fleet.ship import Ship


class Fleet:
    _client: InternalClient

    def __init__(self, client: InternalClient):
        self._client = client

    async def get_ships(self, count=-1, limit: int | None = None) -> List[Ship]:
        """Every ship of the agent (all pages). `limit`: page size (the API allows 1-20, default 10)."""
        params = None if limit is None else {"limit": str(limit)}
        return await self._client.get_paginated_list(Ship, url="/my/ships", params=params, max_count=count)

    async def get_ships_with_total(self, count: int = -1, limit: int | None = None) -> Tuple[List[Ship], int]:
        """Our ships plus their total (`meta.total`): the list is complete if it has that many."""
        params = None if limit is None else {"limit": str(limit)}
        return await self._client.get_paginated_list_with_total(Ship, url="/my/ships", params=params, max_count=count)

    async def get_ship(self, ship_symbol) -> Ship:
        return await self._client.get(Ship, url=f"/my/ships/{ship_symbol}")

    async def orbit(self, ship_symbol: str) -> NavResponse:
        return await self._client.post(NavResponse, url=f"/my/ships/{ship_symbol}/orbit")

    async def dock(self, ship_symbol: str) -> NavResponse:
        return await self._client.post(NavResponse, url=f"/my/ships/{ship_symbol}/dock")

    async def navigate(self, ship_symbol: str, waypoint_symbol: str) -> NavigateResponse:
        return await self._client.post(NavigateResponse, url=f"/my/ships/{ship_symbol}/navigate",
                                       req_data=NavigateReq(waypointSymbol=waypoint_symbol))

    async def refuel(self, ship_symbol: str, units: int | None = None,
                     from_cargo: bool | None = None) -> RefuelResponse:
        return await self._client.post(RefuelResponse, url=f"/my/ships/{ship_symbol}/refuel",
                                       req_data=RefuelReq(units=units, fromCargo=from_cargo))
