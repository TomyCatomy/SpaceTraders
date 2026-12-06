"""Request and response bodies of ship actions (orbit, dock, navigate, refuel)."""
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
