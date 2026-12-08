"""A ship's build: crew, frame, reactor, engine, modules and mounts."""
from typing import List, Optional

from pydantic import BaseModel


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
