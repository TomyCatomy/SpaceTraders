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
