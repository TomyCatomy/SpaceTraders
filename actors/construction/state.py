"""SupplyConstruction's state: what it reads off the ship and the site, and which phase comes next."""
from enum import StrEnum
from typing import Literal

from actors.supply import DropOffState
from actors.travel import TravelState
from models.fleet.ship import Ship, ShipCargo
from models.systems.jump_gate import Construction
from runtime.actor import Call, Outcome


class ConstructionError(Exception):
    """The site cannot take this material. Permanent: retrying cannot help."""


class SupplyPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_SITE = "SAW_SITE"
    ARRIVED = "ARRIVED"
    SUPPLY = "SUPPLY"


class SupplyConstructionState(DropOffState):
    kind: Literal["construction_supply"] = "construction_supply"
    phase: SupplyPhase = SupplyPhase.SHIP

    site: str  # the waypoint under construction

    # The ship, as last seen. While in transit, `location` is where it is going.
    location: str | None = None
    nav_status: str | None = None

    # The material at the site, as last seen.
    required: int = 0
    fulfilled: int = 0
    target: int | None = None  # with `max_units`: the material's `fulfilled` to stop at; fixed at the first read


def see_ship(s: SupplyConstructionState, ship: Ship) -> None:
    nav = ship.nav
    s.location, s.nav_status = nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    see_cargo(s, ship.cargo)


def see_cargo(s: SupplyConstructionState, cargo: ShipCargo) -> None:
    s.cargo = {item.symbol: item.units for item in cargo.inventory}


def see_site(s: SupplyConstructionState, construction: Construction) -> None:
    material = next((m for m in construction.materials if m.tradeSymbol == s.good), None)
    if material is None:
        raise ConstructionError(f"{s.site} does not need {s.good}")
    s.required, s.fulfilled = material.required, material.fulfilled


def units_to_supply(s: SupplyConstructionState) -> int:
    """From the cargo and the site as last read: how many units the next supply hands over."""
    units = min(s.cargo.get(s.good, 0), s.required - s.fulfilled)
    if s.target is not None:
        units = min(units, s.target - s.fulfilled)
    return max(0, units)


def next_phase(s: SupplyConstructionState) -> Outcome:
    if units_to_supply(s) <= 0:
        return None
    if s.location != s.site or s.nav_status != "DOCKED":
        return Call(TravelState(ship=s.ship, dest=s.site, dock=True, allow_burn=s.burn, time_value=s.time_value),
                    then=SupplyPhase.ARRIVED)
    return SupplyPhase.SUPPLY
