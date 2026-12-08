"""A jump gate's connections, and the construction of a waypoint still being built (a jump gate)."""
from pydantic import BaseModel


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
