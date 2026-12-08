"""Request and response bodies of ship actions (orbit, dock, navigate, jump, flight mode, refuel, purchase, sell,
extract, transfer, jettison) and of buying a ship (POST /my/ships)."""
from typing import List, Optional

from pydantic import BaseModel, Field

from models.agents.agent import Agent
from models.fleet.ship import Fuel, Ship, ShipCargo, ShipCooldown, ShipNav
from models.systems.market import Transaction
from models.systems.shipyard import ShipyardTransaction


class NavigateReq(BaseModel):
    waypointSymbol: str


class JumpResponse(BaseModel):
    """Body of `POST .../jump` (spec: nav, cooldown, transaction, agent). The ship is in orbit at the destination
    gate at once; `transaction` is the ANTIMATTER bought at the origin gate's market for the jump."""
    nav: ShipNav
    cooldown: ShipCooldown
    transaction: Transaction
    agent: Agent


class RefuelReq(BaseModel):
    units: Optional[int] = None  # None fills the tank
    fromCargo: Optional[bool] = None


class NavResponse(BaseModel):
    """Body of orbit and dock responses."""
    nav: ShipNav


class NavigateResponse(BaseModel):
    nav: ShipNav
    fuel: Fuel
    events: List[dict] = []


class RefuelResponse(BaseModel):
    agent: Agent
    fuel: Fuel
    cargo: Optional[ShipCargo] = None
    transaction: Transaction


class FlightModeReq(BaseModel):
    flightMode: str  # CRUISE, DRIFT, BURN or STEALTH


class NavUpdateResponse(BaseModel):
    """Body of the PATCH nav (flight mode) response."""
    nav: ShipNav
    fuel: Fuel
    events: List[dict] = []


class TradeCargoReq(BaseModel):
    """Body of purchase and sell requests."""
    symbol: str
    units: int  # >= 1; at most the good's tradeVolume per transaction


class TradeCargoResponse(BaseModel):
    """Body of purchase and sell responses."""
    agent: Agent
    cargo: ShipCargo
    transaction: Transaction


PurchaseCargoReq = SellCargoReq = TradeCargoReq
PurchaseCargoResponse = SellCargoResponse = TradeCargoResponse


class PurchaseShipReq(BaseModel):
    """Body of POST /my/ships. One of the agent's ships must be at `waypointSymbol`, a shipyard selling `shipType`."""
    shipType: str  # e.g. SHIP_MINING_DRONE
    waypointSymbol: str


class PurchaseShipResponse(BaseModel):
    agent: Agent
    ship: Ship
    transaction: ShipyardTransaction


class ExtractionYield(BaseModel):
    symbol: str  # the good extracted
    units: int  # units placed in the hold (at most its free room)


class Extraction(BaseModel):
    shipSymbol: str
    yield_: ExtractionYield = Field(alias="yield")


class ExtractResponse(BaseModel):
    """Body of `POST .../extract` and `POST .../extract/survey`. The cooldown starts at once (extract and survey share
    the reactor cooldown); `modifiers` (e.g. UNSTABLE) and `events` (wear) are kept as plain dicts."""
    extraction: Extraction
    cooldown: ShipCooldown
    cargo: ShipCargo
    modifiers: List[dict] = []
    events: List[dict] = []


class SiphonResponse(BaseModel):
    """Body of `POST .../siphon` (gas giants; no surveys). Same shape as an extraction, under `siphon`."""
    siphon: Extraction
    cooldown: ShipCooldown
    cargo: ShipCargo
    events: List[dict] = []

    @property
    def extraction(self) -> Extraction:
        return self.siphon


class TransferCargoReq(BaseModel):
    tradeSymbol: str
    units: int  # >= 1
    shipSymbol: str  # the receiving ship


class TransferCargoResponse(BaseModel):
    """`cargo`: the sending ship's hold after the transfer; `targetCargo`: the receiving ship's."""
    cargo: ShipCargo
    targetCargo: Optional[ShipCargo] = None


class JettisonReq(BaseModel):
    symbol: str
    units: int  # >= 1


class JettisonResponse(BaseModel):
    cargo: ShipCargo
