from typing import List

from client.httpx_wrapping.internal_client import InternalClient
from models.contracts.actions import (
    AcceptContractResponse,
    DeliverContractReq,
    DeliverContractResponse,
    FulfillContractResponse,
    NegotiateContractResponse,
)
from models.contracts.contract import Contract


class Contracts:
    _client: InternalClient

    def __init__(self, client: InternalClient):
        self._client = client

    async def get_contract_list(self, count=-1) -> List[Contract]:
        return await self._client.get_paginated_list(Contract, "/my/contracts", max_count=count)

    async def get_contract(self, contract_id: str) -> Contract:
        return await self._client.get(Contract, url=f"/my/contracts/{contract_id}")

    async def accept(self, contract_id: str) -> AcceptContractResponse:
        return await self._client.post(AcceptContractResponse, url=f"/my/contracts/{contract_id}/accept")

    async def deliver(self, contract_id: str, ship_symbol: str, trade_symbol: str,
                      units: int) -> DeliverContractResponse:
        """The ship must be docked at the term's destination with the goods in its cargo."""
        return await self._client.post(DeliverContractResponse, url=f"/my/contracts/{contract_id}/deliver",
                                       req_data=DeliverContractReq(shipSymbol=ship_symbol, tradeSymbol=trade_symbol,
                                                                   units=units))

    async def fulfill(self, contract_id: str) -> FulfillContractResponse:
        return await self._client.post(FulfillContractResponse, url=f"/my/contracts/{contract_id}/fulfill")

    async def negotiate(self, ship_symbol: str) -> Contract:
        """Offer a new contract from the faction at the ship's waypoint (`POST /my/ships/{ship}/negotiate/contract`).
        Refused (4511) while the agent already has an unfulfilled contract."""
        response = await self._client.post(NegotiateContractResponse,
                                           url=f"/my/ships/{ship_symbol}/negotiate/contract")
        return response.contract
