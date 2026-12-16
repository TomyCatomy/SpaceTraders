from typing import List, Tuple

from client.httpx_wrapping.internal_client import InternalClient
from models.systems.jump_gate import Construction, JumpGate, SupplyConstructionReq, SupplyConstructionResponse
from models.systems.market import Market
from models.systems.shipyard import Shipyard
from models.systems.supply_chain import SupplyChain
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
        waypoints, _total = await self.list_waypoints_with_total(system_symbol, count, traits, limit)
        return waypoints

    async def list_waypoints_with_total(self, system_symbol: str, count: int = -1, traits: str | None = None,
                                        limit: int | None = None) -> Tuple[List[Waypoint], int]:
        """`list_waypoints` plus the query's total (`meta.total`): the list is complete if it has that many."""
        params = {}
        if traits is not None:
            params["traits"] = traits
        if limit is not None:
            params["limit"] = str(limit)
        return await self._client.get_paginated_list_with_total(response_item_type=Waypoint,
                                                                url=f"/systems/{system_symbol}/waypoints",
                                                                params=params or None, max_count=count)

    async def get_waypoint(self, system_symbol: str, waypoint_symbol) -> Waypoint:
        waypoint: Waypoint = await self._client.get(response_type=Waypoint,
                                                    url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}")
        return waypoint

    async def get_market(self, system_symbol: str, waypoint_symbol) -> Market:
        market: Market = await self._client.get(response_type=Market,
                                                url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}/market")
        return market

    async def get_supply_chain(self) -> SupplyChain:
        """Which imports make each export, for the whole game (`GET /market/supply-chain`); rarely changes."""
        return await self._client.get(response_type=SupplyChain, url="/market/supply-chain")

    async def get_shipyard(self, system_symbol: str, waypoint_symbol: str) -> Shipyard:
        """The ship types a shipyard sells; prices and specs (`ships`) only while one of our ships is there. Find
        shipyards with `list_waypoints(system, traits="SHIPYARD")`."""
        return await self._client.get(response_type=Shipyard,
                                      url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}/shipyard")

    async def get_jump_gate(self, system_symbol: str, waypoint_symbol: str) -> JumpGate:
        """The gates a jump from this JUMP_GATE waypoint reaches (also while it is under construction)."""
        return await self._client.get(response_type=JumpGate,
                                      url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}/jump-gate")

    async def get_construction(self, system_symbol: str, waypoint_symbol: str) -> Construction:
        """What a waypoint under construction (a jump gate) still needs: materials required and fulfilled."""
        return await self._client.get(response_type=Construction,
                                      url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}/construction")

    async def supply_construction(self, system_symbol: str, waypoint_symbol: str, ship_symbol: str,
                                  trade_symbol: str, units: int) -> SupplyConstructionResponse:
        """Hand `units` of a material from the ship's hold to the construction site it is docked at. Not idempotent:
        each call moves more units (the response shows the site's materials and the ship's hold)."""
        body = SupplyConstructionReq(shipSymbol=ship_symbol, tradeSymbol=trade_symbol, units=units)
        return await self._client.post(SupplyConstructionResponse, req_data=body,
                                       url=f"/systems/{system_symbol}/waypoints/{waypoint_symbol}/construction/supply")
