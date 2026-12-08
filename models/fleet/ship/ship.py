"""The Ship model."""
from typing import List

from pydantic import BaseModel

from models.fleet.ship.nav import ShipNav
from models.fleet.ship.parts import Mount, ShipCrew, ShipEngine, ShipFrame, ShipModule, ShipReactor
from models.fleet.ship.status import Fuel, ShipCargo, ShipCooldown


class ShipRegistration(BaseModel):
    name: str
    factionSymbol: str
    role: str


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
