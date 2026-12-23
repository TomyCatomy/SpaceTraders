"""The shapes around the game data in HQ's answers."""
from datetime import datetime

from pydantic import BaseModel

from scripts.startup.api.game import Contract, Market, SupplyChain


class ShipyardShipType(BaseModel):
    type: str


class Shipyard(BaseModel):
    shipTypes: list[ShipyardShipType]


class ShipyardRead(BaseModel):
    symbol: str
    shipyard: Shipyard


class ShipPrice(BaseModel):
    ship_type: str
    purchase_price: int


class MarketRead(BaseModel):
    market: Market


class Connection(BaseModel):
    gate: str


class Gate(BaseModel):
    connections: list[Connection]
    connections_read: bool


class SupplyChainRead(SupplyChain):
    fetched_at: datetime


class ContractRead(BaseModel):
    contract: Contract


class Engine(BaseModel):
    speed: int


class Ship(BaseModel):
    symbol: str
    engine: Engine


class ShipRead(BaseModel):
    ship: Ship


class Destination(BaseModel):
    symbol: str


class Route(BaseModel):
    destination: Destination
    departureTime: datetime
    arrival: datetime


class Nav(BaseModel):
    status: str
    route: Route


class Cooldown(BaseModel):
    expiration: datetime | None = None


class CargoItem(BaseModel):
    symbol: str
    units: int


class Cargo(BaseModel):
    capacity: int
    units: int
    inventory: list[CargoItem] = []


class ShipState(BaseModel):
    """What the checks read of a ship in `/fleet/details`."""
    symbol: str
    nav: Nav
    cooldown: Cooldown
    cargo: Cargo


class ShipStateRead(BaseModel):
    ship: ShipState
