from typing import List

from client.httpx_wrapping.internal_client import InternalClient
from models.systems.market import Market
from models.systems.system import System
from models.systems.waypoint import Waypoint


class Systems:
    _client: InternalClient

    def __init__(self, client: InternalClient):
        self._client = client

    async def list_systems(self, count: int) -> List[System]:
        systems: List[System] = await self._client.get_paginated_list(response_item_type=System,
                                                                      url="/systems", max_count=count)
        return systems

    async def get_system(self, system_symbol: str) -> System:
        system: System = await self._client.get(response_type=System, url=f"/systems/{system_symbol}")
        return system

    async def list_waypoints(self, system_symbol: str, count: int = -1, traits: str | None = None,
                             limit: int | None = None) -> List[Waypoint]:
        """
        :param traits: Only waypoints with this trait, e.g. "MARKETPLACE".
        :param limit: Page size (the API allows 1-20, default 10); larger pages mean fewer requests.
        """
        params = {}
        if traits is not None:
            params["traits"] = traits
        if limit is not None:
            params["limit"] = str(limit)
        waypoints: List[Waypoint] = await self._client.get_paginated_list(response_item_type=Waypoint,
                                                                          url=f"/systems/{system_symbol}/waypoints",
                                                                          params=params or None,
                                                                          max_count=count)
        return waypoints

    async def get_waypoint(self, system_symbol: str, waypoint_symbol) -> Waypoint:
        waypoint: Waypoint = await self._client.get(response_type=Waypoint,
                                                    url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}")
        return waypoint

    async def get_market(self, system_symbol: str, waypoint_symbol) -> Market:
        market: Market = await self._client.get(response_type=Market,
                                                url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}/market")
        return market
