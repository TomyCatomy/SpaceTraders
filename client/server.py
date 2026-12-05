from client.httpx_wrapping.internal_client import InternalClient
from models import api


class Server:
    """Global and Data endpoints: server status, error codes, and the market supply chain."""

    def __init__(self, client: InternalClient):
        self._client = client

    async def get_status(self) -> api.GetStatusResponse:
        """Server status, stats, leaderboards and reset dates. Needs no token."""
        return await self._client.call_raw(api.GetStatusResponse, "GET", "/")

    async def get_error_codes(self) -> list[api.GetErrorCodesResponseErrorCode]:
        """The game error codes that ``ApiError.code`` can hold."""
        response = await self._client.call_raw(api.GetErrorCodesResponse, "GET", "/error-codes")
        return response.errorCodes

    async def get_supply_chain(self) -> dict[str, list[str]]:
        """Maps each exported trade good to the goods that must be imported to produce it."""
        response = await self._client.get(api.GetSupplyChainResponse, "/market/supply-chain")
        return response.exportToImportMap
