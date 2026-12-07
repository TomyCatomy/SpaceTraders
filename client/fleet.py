from typing import List, Tuple

from client.httpx_wrapping.internal_client import InternalClient
from models.fleet.actions import (
    FlightModeReq,
    JettisonReq,
    JettisonResponse,
    NavigateReq,
    NavigateResponse,
    NavResponse,
    NavUpdateResponse,
    PurchaseShipReq,
    PurchaseShipResponse,
    RefuelReq,
    RefuelResponse,
    TradeCargoReq,
    TradeCargoResponse,
    TransferCargoReq,
    TransferCargoResponse,
)
from models.fleet.ship import Ship, ShipCargo
from models.fleet.survey import Cooldown, CreateSurveyResponse, ExtractResponse, Survey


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

    async def set_flight_mode(self, ship_symbol: str, flight_mode: str) -> NavUpdateResponse:
        """CRUISE, DRIFT, BURN or STEALTH; applies to every later navigate until changed."""
        return await self._client.patch(NavUpdateResponse, url=f"/my/ships/{ship_symbol}/nav",
                                        req_data=FlightModeReq(flightMode=flight_mode))

    async def get_cargo(self, ship_symbol: str) -> ShipCargo:
        return await self._client.get(ShipCargo, url=f"/my/ships/{ship_symbol}/cargo")

    async def purchase(self, ship_symbol: str, trade_symbol: str, units: int) -> TradeCargoResponse:
        """Buy cargo at the market where the ship is docked; at most the good's `tradeVolume` units per call."""
        return await self._client.post(TradeCargoResponse, url=f"/my/ships/{ship_symbol}/purchase",
                                       req_data=TradeCargoReq(symbol=trade_symbol, units=units))

    async def sell(self, ship_symbol: str, trade_symbol: str, units: int) -> TradeCargoResponse:
        return await self._client.post(TradeCargoResponse, url=f"/my/ships/{ship_symbol}/sell",
                                       req_data=TradeCargoReq(symbol=trade_symbol, units=units))

    async def transfer(self, ship_symbol: str, trade_symbol: str, units: int, to_ship: str) -> TransferCargoResponse:
        """Move cargo from `ship_symbol` to `to_ship`. Both must be at the same waypoint and both docked or both in
        orbit, and the receiver must have room. Not idempotent."""
        return await self._client.post(TransferCargoResponse, url=f"/my/ships/{ship_symbol}/transfer",
                                       req_data=TransferCargoReq(tradeSymbol=trade_symbol, units=units,
                                                                 shipSymbol=to_ship))

    async def create_survey(self, ship_symbol: str) -> CreateSurveyResponse:
        """
        Survey the waypoint the ship orbits (needs a surveyor mount; an asteroid-type waypoint). Not idempotent: every
        call creates new surveys and starts a cooldown (`response.cooldown`) during which the ship cannot survey or
        extract (409, error 4000).
        """
        return await self._client.post(CreateSurveyResponse, url=f"/my/ships/{ship_symbol}/survey")

    async def extract(self, ship_symbol: str, survey: Survey | None = None) -> ExtractResponse:
        """
        Mine the waypoint the ship orbits (needs a mining laser; an asteroid-type waypoint), with `survey` to target its
        deposits (sent verbatim: `Survey.to_api()`). Not idempotent: each call adds a yield and starts a cooldown.
        A survey the server rejects fails with one of `client.errors.SURVEY_UNUSABLE_CODES`.
        """
        if survey is None:
            return await self._client.post(ExtractResponse, url=f"/my/ships/{ship_symbol}/extract")
        return await self._client.post_json(ExtractResponse, url=f"/my/ships/{ship_symbol}/extract/survey",
                                            body=survey.to_api())

    async def jettison(self, ship_symbol: str, trade_symbol: str, units: int) -> JettisonResponse:
        """Throw cargo away (anywhere, docked or not). Not idempotent."""
        return await self._client.post(JettisonResponse, url=f"/my/ships/{ship_symbol}/jettison",
                                       req_data=JettisonReq(symbol=trade_symbol, units=units))

    async def get_cooldown(self, ship_symbol: str) -> Cooldown | None:
        """The ship's reactor cooldown, or None if it has none (the API answers 204)."""
        return await self._client.get_or_none(Cooldown, url=f"/my/ships/{ship_symbol}/cooldown")

    async def purchase_ship(self, ship_type: str, waypoint_symbol: str) -> PurchaseShipResponse:
        """Buy a ship of `ship_type` at the shipyard `waypoint_symbol`, where one of our ships must be. Not idempotent:
        every successful call buys another ship (it appears docked at the shipyard)."""
        return await self._client.post(PurchaseShipResponse, url="/my/ships",
                                       req_data=PurchaseShipReq(shipType=ship_type, waypointSymbol=waypoint_symbol))
