"""Request and response bodies of ship actions (orbit, dock, navigate, flight mode, refuel, purchase, sell,
transfer, jettison) and of
buying a ship (POST /my/ships)."""
from typing import List, Optional

from pydantic import BaseModel

from models.agents.agent import Agent
from models.fleet.ship import Fuel, Ship, ShipCargo, ShipNav
from models.systems.market import Transaction
from models.systems.shipyard import ShipyardTransaction


class NavigateReq(BaseModel):
    waypointSymbol: str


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


class TransferCargoReq(BaseModel):
    """Body of POST /my/ships/{ship}/transfer: move cargo to `shipSymbol`, at the same waypoint and in the same nav
    status (both docked or both in orbit)."""
    tradeSymbol: str
    units: int  # >= 1
    shipSymbol: str  # the receiving ship


class TransferCargoResponse(BaseModel):
    cargo: ShipCargo  # the transferring ship's cargo, after the transfer
    targetCargo: ShipCargo  # the receiving ship's cargo, after the transfer


class JettisonReq(BaseModel):
    symbol: str
    units: int  # >= 1


class JettisonResponse(BaseModel):
    cargo: ShipCargo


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
