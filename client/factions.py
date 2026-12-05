from client.httpx_wrapping.internal_client import InternalClient
from models import api


class Factions:
    def __init__(self, client: InternalClient):
        self._client = client

    async def list_factions(self, count: int | None = None) -> list[api.Faction]:
        return await self._client.get_paginated_list(api.Faction, "/factions", max_count=count)

    async def get_faction(self, faction_symbol: api.FactionSymbol | str) -> api.Faction:
        return await self._client.get(api.Faction, f"/factions/{faction_symbol}")

    async def get_my_factions(self, count: int | None = None) -> list[api.GetMyFactionsItem]:
        """Your agent's reputation with each faction."""
        return await self._client.get_paginated_list(api.GetMyFactionsItem, "/my/factions", max_count=count)
