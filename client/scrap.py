"""The scrap endpoints, mixed into `Fleet`."""
from client.httpx_wrapping.internal_client import InternalClient
from models.fleet.scrap import ScrapQuoteResponse, ScrapShipResponse


class ScrapCalls:
    _client: InternalClient

    async def get_scrap_ship(self, ship_symbol: str) -> ScrapQuoteResponse:
        """What scrapping the ship would pay; it must be docked at a shipyard. Changes nothing."""
        return await self._client.get(ScrapQuoteResponse, url=f"/my/ships/{ship_symbol}/scrap")

    async def scrap_ship(self, ship_symbol: str) -> ScrapShipResponse:
        """Scrap the ship (docked at a shipyard): it is removed from the game for good."""
        return await self._client.post(ScrapShipResponse, url=f"/my/ships/{ship_symbol}/scrap")
