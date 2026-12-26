"""NavigateTo's state, and which phase follows arrival, docking and refuelling."""
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import model_validator

from runtime.actor import Outcome
from runtime.leases import ship_lease
from runtime.state import BaseState


class NavigatePhase(StrEnum):
    ORBIT = "ORBIT"
    MODE = "MODE"  # set the flight mode
    NAVIGATE = "NAVIGATE"
    ARRIVE = "ARRIVE"
    DOCK = "DOCK"
    REFUEL = "REFUEL"
    FUEL_MARKET = "FUEL_MARKET"  # read FUEL's trade volume, before buying it as cargo
    BUY_FUEL = "BUY_FUEL"  # buy FUEL into the hold, up to the trade volume per step
    CARGO_REFUEL = "CARGO_REFUEL"  # move FUEL from the hold into the tank


class NavigateState(BaseState):
    kind: Literal["navigate"] = "navigate"
    phase: NavigatePhase = NavigatePhase.ORBIT

    ship: str
    dest: str
    dock: bool = True
    refuel: bool = False  # implies dock
    flight_mode: str = "CRUISE"  # CRUISE, BURN or DRIFT (STEALTH works too, but no planner uses it)
    buy_fuel_to: int | None = None  # buy FUEL until the hold has this many units (implies dock)
    cargo_fuel_to: int | None = None  # move FUEL into the tank until the hold has this many units (implies dock)

    # What we last knew about the ship. A caller that already knows can fill these in to save calls.
    nav_status: str | None = None  # DOCKED / IN_ORBIT / IN_TRANSIT
    location: str | None = None
    fuel: int | None = None
    fuel_capacity: int | None = None
    arrival: datetime | None = None
    ship_mode: str | None = None  # the ship's flight mode; None: unknown
    cargo_fuel: int | None = None  # FUEL units in the hold; None: unknown (needed only with a cargo fuel target)
    fuel_trade_volume: int | None = None  # most FUEL units per purchase here, once read
    unpaid: bool = False  # a fuel purchase was refused for lack of credits (4600) and skipped

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    @model_validator(mode="after")
    def _refuel_needs_dock(self) -> "NavigateState":
        if self.refuel or self.buy_fuel_to is not None or self.cargo_fuel_to is not None:
            self.dock = True
        return self


def _after_arrival(s: NavigateState) -> Outcome:
    if s.nav_status == "DOCKED":
        return _after_dock(s)
    return NavigatePhase.DOCK if s.dock else None


def _before_navigate(s: NavigateState) -> Outcome:
    """In orbit away from the destination: set the flight mode if needed, then navigate."""
    return NavigatePhase.NAVIGATE if s.ship_mode == s.flight_mode else NavigatePhase.MODE


def _after_dock(s: NavigateState) -> Outcome:
    if s.refuel and (s.fuel is None or s.fuel_capacity is None or s.fuel < s.fuel_capacity):
        return NavigatePhase.REFUEL
    if s.buy_fuel_to is not None and (s.cargo_fuel is None or s.cargo_fuel < s.buy_fuel_to):
        return NavigatePhase.BUY_FUEL if s.fuel_trade_volume else NavigatePhase.FUEL_MARKET
    if s.cargo_fuel_to is not None and (s.cargo_fuel is None or s.cargo_fuel > s.cargo_fuel_to):
        return NavigatePhase.CARGO_REFUEL
    return None


def cargo_fuel(cargo) -> int:
    """FUEL units in a ShipCargo."""
    return sum(item.units for item in cargo.inventory if item.symbol == "FUEL")
