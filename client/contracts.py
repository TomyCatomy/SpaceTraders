from client.httpx_wrapping.internal_client import InternalClient
from models import api


class Contracts:
    def __init__(self, client: InternalClient):
        self._client = client

    async def list_contracts(self, count: int | None = None) -> list[api.Contract]:
        return await self._client.get_paginated_list(api.Contract, "/my/contracts", max_count=count)

    async def get_contract(self, contract_id: str) -> api.Contract:
        return await self._client.get(api.Contract, f"/my/contracts/{contract_id}")

    async def accept_contract(self, contract_id: str) -> api.AcceptContractResponse:
        return await self._client.post(api.AcceptContractResponse, f"/my/contracts/{contract_id}/accept")

    async def deliver_contract(self, contract_id: str, ship_symbol: str, trade_symbol: api.TradeSymbol | str,
                               units: int) -> api.DeliverContractResponse:
        req = api.DeliverContractRequest(shipSymbol=ship_symbol, tradeSymbol=trade_symbol, units=units)
        return await self._client.post(api.DeliverContractResponse, f"/my/contracts/{contract_id}/deliver", req)

    async def fulfill_contract(self, contract_id: str) -> api.FulfillContractResponse:
        return await self._client.post(api.FulfillContractResponse, f"/my/contracts/{contract_id}/fulfill")

    async def negotiate_contract(self, ship_symbol: str) -> api.Contract:
        """Negotiate a new contract with the faction at the waypoint the (docked) ship is at."""
        response = await self._client.post(api.NegotiateContractResponse,
                                           f"/my/ships/{ship_symbol}/negotiate/contract")
        return response.contract
