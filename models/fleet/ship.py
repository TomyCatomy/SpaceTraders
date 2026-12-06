from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class ShipRegistration(BaseModel):
    name: str
    factionSymbol: str
    role: str


class ShipNavRouteWaypoint(BaseModel):
    symbol: str
    type: str
    systemSymbol: str
    x: int
    y: int


class ShipRoute(BaseModel):
    destination: ShipNavRouteWaypoint
    origin: ShipNavRouteWaypoint
    departureTime: datetime
    arrival: datetime


# Name used by the API spec.
ShipNavRoute = ShipRoute


class ShipNav(BaseModel):
    systemSymbol: str
    waypointSymbol: str
    route: ShipRoute
    status: str
    flightMode: str


class ShipCrew(BaseModel):
    current: int
    required: int
    capacity: int
    rotation: str
    morale: int
    wages: int


class Requirements(BaseModel):
    power: Optional[int] = None
    crew: Optional[int] = None
    slots: Optional[int] = None


class ShipFrame(BaseModel):
    symbol: str
    name: str
    description: str
    condition: float
    integrity: float
    moduleSlots: int
    mountingPoints: int
    fuelCapacity: int
    requirements: Requirements
    quality: Optional[int] = None


class ShipReactor(BaseModel):
    symbol: str
    name: str
    description: str
    condition: float
    integrity: float
    powerOutput: int
    requirements: Requirements
    quality: Optional[int] = None


class ShipEngine(BaseModel):
    symbol: str
    name: str
    description: str
    condition: float
    integrity: float
    speed: int
    requirements: Requirements
    quality: Optional[int] = None


class ShipCooldown(BaseModel):
    shipSymbol: str
    totalSeconds: int
    remainingSeconds: int
    expiration: Optional[datetime] = None


class ShipModule(BaseModel):
    symbol: str
    capacity: Optional[int] = None
    range: Optional[int] = None
    name: str
    description: str
    requirements: Requirements


class Mount(BaseModel):
    symbol: str
    name: str
    description: Optional[str] = None
    strength: Optional[int] = None
    deposits: Optional[List[str]] = None
    requirements: Requirements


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


class Ship(BaseModel):
    symbol: str
    registration: ShipRegistration
    nav: ShipNav
    crew: ShipCrew
    frame: ShipFrame
    reactor: ShipReactor
    engine: ShipEngine
    cooldown: ShipCooldown
    modules: List[ShipModule]
    mounts: List[Mount]
    cargo: ShipCargo
    fuel: Fuel
