"""A ship's changing supplies: cargo, fuel and cooldown."""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class ShipCooldown(BaseModel):
    shipSymbol: str
    totalSeconds: int
    remainingSeconds: int
    expiration: Optional[datetime] = None


class ShipInventoryItem(BaseModel):
    symbol: str
    name: str
    description: str
    units: int


class ShipCargo(BaseModel):
    capacity: int
    units: int
    inventory: List[ShipInventoryItem]


class ConsumedFuel(BaseModel):
    amount: int
    timestamp: datetime


class Fuel(BaseModel):
    current: int
    capacity: int
    # Only present when an action has consumed fuel.
    consumed: Optional[ConsumedFuel] = None
