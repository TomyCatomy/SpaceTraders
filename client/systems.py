from typing import Iterable

from client.httpx_wrapping.internal_client import InternalClient
from models import api

TraitFilter = api.WaypointTraitSymbol | str | Iterable[api.WaypointTraitSymbol | str]


class Systems:
    def __init__(self, client: InternalClient):
        self._client = client

    async def list_systems(self, count: int | None = None) -> list[api.System]:
        """There are thousands of systems: pass ``count`` unless you really want every page."""
        return await self._client.get_paginated_list(api.System, "/systems", max_count=count)

    async def get_system(self, system_symbol: str) -> api.System:
        return await self._client.get(api.System, f"/systems/{system_symbol}")

    async def list_waypoints(self, system_symbol: str, count: int | None = None,
                             type: api.WaypointType | str | None = None,
                             traits: TraitFilter | None = None) -> list[api.Waypoint]:
        """List a system's waypoints, optionally filtered by waypoint type and by one or more traits."""
        if traits is not None and not isinstance(traits, str):
            traits = [str(trait) for trait in traits]
        params = {"type": None if type is None else str(type), "traits": traits}
        return await self._client.get_paginated_list(api.Waypoint, f"/systems/{system_symbol}/waypoints",
                                                     params=params, max_count=count)

    async def get_waypoint(self, system_symbol: str, waypoint_symbol: str) -> api.Waypoint:
        return await self._client.get(api.Waypoint, _waypoint_url(system_symbol, waypoint_symbol))

    async def get_market(self, system_symbol: str, waypoint_symbol: str) -> api.Market:
        """Prices and transactions are only included when one of your ships is at the waypoint."""
        return await self._client.get(api.Market, f"{_waypoint_url(system_symbol, waypoint_symbol)}/market")

    async def get_shipyard(self, system_symbol: str, waypoint_symbol: str) -> api.Shipyard:
        """Ship details and prices are only included when one of your ships is at the waypoint."""
        return await self._client.get(api.Shipyard, f"{_waypoint_url(system_symbol, waypoint_symbol)}/shipyard")

    async def get_jump_gate(self, system_symbol: str, waypoint_symbol: str) -> api.JumpGate:
        return await self._client.get(api.JumpGate, f"{_waypoint_url(system_symbol, waypoint_symbol)}/jump-gate")

    async def get_construction(self, system_symbol: str, waypoint_symbol: str) -> api.Construction:
        return await self._client.get(api.Construction,
                                      f"{_waypoint_url(system_symbol, waypoint_symbol)}/construction")

    async def supply_construction(self, system_symbol: str, waypoint_symbol: str, ship_symbol: str,
                                  trade_symbol: api.TradeSymbol | str, units: int) -> api.SupplyConstructionResponse:
        req = api.SupplyConstructionRequest(shipSymbol=ship_symbol, tradeSymbol=trade_symbol, units=units)
        return await self._client.post(api.SupplyConstructionResponse,
                                       f"{_waypoint_url(system_symbol, waypoint_symbol)}/construction/supply", req)


def _waypoint_url(system_symbol: str, waypoint_symbol: str) -> str:
    return f"/systems/{system_symbol}/waypoints/{waypoint_symbol}"
