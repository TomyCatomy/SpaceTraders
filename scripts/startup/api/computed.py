"""What HQ computes over its cache and ledger, as the script's own types."""
from pydantic import BaseModel


class SiteRank(BaseModel):
    """One row of `/systems/{s}/extraction-sites`."""
    waypoint: str
    value_per_unit: float | None = None
    reachable: bool | None = None
    found: list[str] = []  # the goods the site yields


class FlightTime(BaseModel):
    ship: str
    site: str
    seconds: int | None = None


class ScoutPlan(BaseModel):
    markets: int
    probes: int
    rotation_seconds: float


class SurveyTour(BaseModel):
    takes: bool


class Module(BaseModel):
    symbol: str
    capacity: int | None = None


class Mount(BaseModel):
    symbol: str


class Frame(BaseModel):
    fuelCapacity: int


class Engine(BaseModel):
    speed: int


class ShipSpec(BaseModel):
    """What a ship of a type comes with (`/ship-types/specs`)."""
    frame: Frame
    engine: Engine
    modules: list[Module] = []
    mounts: list[Mount] = []


class TradeRate(BaseModel):
    credits_per_hour: float


class UnitPrice(BaseModel):
    per_unit: float | None


class Room(BaseModel):
    room: int | None
