"""A jump gate's connections, and the construction of a waypoint still being built (a jump gate)."""
from pydantic import BaseModel

from models.fleet.ship import ShipCargo


class JumpGate(BaseModel):
    symbol: str
    connections: list[str]  # the gates (waypoint symbols in other systems) a jump from here can reach


class ConstructionMaterial(BaseModel):
    tradeSymbol: str
    required: int
    fulfilled: int


class Construction(BaseModel):
    symbol: str
    materials: list[ConstructionMaterial]
    isComplete: bool


class SupplyConstructionReq(BaseModel):
    """Body of `POST /systems/{system}/waypoints/{waypoint}/construction/supply`."""
    shipSymbol: str
    tradeSymbol: str
    units: int  # >= 1


class SupplyConstructionResponse(BaseModel):
    """The site after the supply, and the supplying ship's hold."""
    construction: Construction
    cargo: ShipCargo
