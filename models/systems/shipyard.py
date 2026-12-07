"""A shipyard (GET /systems/{system}/waypoints/{waypoint}/shipyard). Checked against the OpenAPI spec."""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel

from models.fleet.ship import Mount, ShipEngine, ShipFrame, ShipModule, ShipReactor


class ShipyardShipType(BaseModel):
    """An entry of `shipTypes` (the spec's inline object): a type the shipyard sells, e.g. SHIP_MINING_DRONE."""
    type: str


class ShipyardShipCrew(BaseModel):
    required: int
    capacity: int


class ShipyardShip(BaseModel):
    """A ship type for sale, with its price and what a bought ship comes with. Only shown while one of the agent's
    ships is at the shipyard."""
    type: str
    name: str
    description: str
    activity: Optional[str] = None
    supply: str
    purchasePrice: int
    frame: ShipFrame
    reactor: ShipReactor
    engine: ShipEngine
    modules: List[ShipModule]
    mounts: List[Mount]
    crew: ShipyardShipCrew


class ShipyardTransaction(BaseModel):
    waypointSymbol: str
    shipSymbol: str  # deprecated in the spec: the ship TYPE, not the bought ship's symbol
    shipType: str
    price: int
    agentSymbol: str
    timestamp: datetime


class Shipyard(BaseModel):
    symbol: str
    shipTypes: List[ShipyardShipType]  # always present
    modificationsFee: int
    # Only present while one of the agent's ships is at the waypoint.
    transactions: Optional[List[ShipyardTransaction]] = None
    ships: Optional[List[ShipyardShip]] = None
