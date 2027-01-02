"""SellAtMarket's state: what it reads off the ship and the market, and which phase comes next."""
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from actors.supply import DropOffState
from actors.travel import TravelState
from models.fleet.ship import Ship, ShipCargo
from runtime.actor import Call, Outcome


class MarketDropError(Exception):
    """The market does not trade the good. Permanent: retrying cannot help."""


class MarketDropPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    SELL = "SELL"


class SaleLot(BaseModel):
    """One sale: `units` at `unit_price` credits each."""
    at: datetime
    units: int
    unit_price: int


class SellAtMarketState(DropOffState):
    kind: Literal["market_drop"] = "market_drop"
    phase: MarketDropPhase = MarketDropPhase.SHIP

    market: str  # the waypoint it sells at
    claim: str | None = None  # an extraction diversion's key (Diversion.contract_id), to learn its deliveries by

    # The ship, as last seen. While in transit, `location` is where it is going.
    location: str | None = None
    nav_status: str | None = None
    start_held: int | None = None  # units of the good aboard at the first read of the ship; fixed
    floor: int | None = None  # units of the good to leave aboard; fixed at the first read of the ship
    trade_volume: int | None = None  # units per transaction, from this visit's read of the market

    lots: list[SaleLot] = []
    earned: int = 0
    unseen_sale: bool = False  # a sale's response may be lost: read the market's price again before ending

    def to_sell(self) -> int:
        return 0 if self.floor is None else max(0, self.cargo.get(self.good, 0) - self.floor)


def see_ship(s: SellAtMarketState, ship: Ship) -> None:
    nav = ship.nav
    s.location, s.nav_status = nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    see_cargo(s, ship.cargo)


def see_cargo(s: SellAtMarketState, cargo: ShipCargo) -> None:
    """Take over the hold. `dropped` is what left it since the first read, so a sale whose response was lost still
    counts once the ship is read again."""
    s.cargo = {item.symbol: item.units for item in cargo.inventory}
    held = s.cargo.get(s.good, 0)
    if s.start_held is None:
        s.start_held = held
        s.floor = 0 if s.max_units is None else max(0, held - max(0, s.max_units))
    s.dropped = s.start_held - held


def next_phase(s: SellAtMarketState) -> Outcome:
    if s.to_sell() <= 0 and not s.unseen_sale:
        return None
    if s.location != s.market or s.nav_status != "DOCKED":
        return Call(TravelState(ship=s.ship, dest=s.market, dock=True, allow_burn=s.burn, time_value=s.time_value),
                    then=MarketDropPhase.ARRIVED)
    if s.unseen_sale and s.to_sell() <= 0:
        return MarketDropPhase.MARKET
    return MarketDropPhase.SELL if s.trade_volume is not None else MarketDropPhase.MARKET
