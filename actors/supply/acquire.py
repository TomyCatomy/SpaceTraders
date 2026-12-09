"""The drop-off and acquisition interfaces, and what an acquisition reads off its ship."""
from datetime import UTC, datetime
from typing import Any

from models.fleet.ship import Ship, ShipCargo
from runtime.leases import ship_lease
from runtime.state import BaseState

WAKE = datetime(2000, 1, 1, tzinfo=UTC)  # a `busy_until` long past: a waiting actor steps at once


class SupplyError(Exception):
    """The supplier cannot provide the good. Permanent: retrying cannot help."""


class DropOffState(BaseState):
    """
    Base of every drop-off ("do Y with the good on this ship"); subclasses declare `kind` and `phase`. The caller
    sets `ship` (and may set `max_units`); a DONE drop-off reports `dropped` and the ship's `cargo`.
    """
    ship: str | None = None
    good: str
    max_units: int | None = None  # at most this many units; None: as many as it takes and the ship holds
    burn: bool = False  # its trips may fly BURN hops (TravelState.allow_burn)
    time_value: float | None = None  # its trips' value of time, credits/s (TravelState.time_value)

    dropped: int = 0  # units it took (lost for a request whose response a crash lost)
    cargo: dict[str, int] = {}  # the ship's hold, as last seen

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship is not None else set()


class AcquireState(BaseState):
    """
    Base of every acquisition ("get `units` more of `good` into `ship`'s hold at `at`"); subclasses declare `kind`
    and `phase`. Done when it gained `units`, or the hold is full. Reports `held`, `gained` and where the ship is.
    """
    ship: str | None = None  # set by whoever calls it
    good: str
    at: str  # where the good is acquired: a market, an asteroid
    units: int  # how many more units to get (may be lowered while it runs: `cut_supply`)
    burn: bool = False  # its trips may fly BURN hops (TravelState.allow_burn)
    time_value: float | None = None  # its trips' value of time, credits/s (TravelState.time_value)

    start_held: int | None = None  # units of `good` aboard at the first read of the ship; fixed
    held: int = 0
    # The ship, as last seen. While in transit, `location` is where it is going.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}

    @property
    def gained(self) -> int:
        return 0 if self.start_held is None else max(0, self.held - self.start_held)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship is not None else set()


def see_ship(s: AcquireState | Any, ship: Ship) -> None:
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    see_cargo(s, ship.cargo)


def see_cargo(s: AcquireState | Any, cargo: ShipCargo) -> None:
    s.cargo_capacity = cargo.capacity
    s.cargo = {item.symbol: item.units for item in cargo.inventory}
    s.held = s.cargo.get(s.good, 0)


def free_room(s: AcquireState | Any) -> int:
    return s.cargo_capacity - sum(s.cargo.values())


def acquired_enough(s: AcquireState) -> bool:
    """Gained `units`, or the hold is full."""
    return s.held >= s.start_held + s.units or free_room(s) <= 0
