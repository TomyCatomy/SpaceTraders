"""Request and response bodies of ship actions (orbit, dock, navigate, flight mode, refuel, purchase, sell)."""
from typing import List, Optional

from pydantic import BaseModel

from models.agents.agent import Agent
from models.fleet.ship import Fuel, ShipCargo, ShipNav
from models.systems.market import Transaction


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


PurchaseCargoReq = SellCargoReq = TradeCargoReq
PurchaseCargoResponse = SellCargoResponse = TradeCargoResponse
