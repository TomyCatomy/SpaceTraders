"""
NavigateTo: get a ship to a waypoint in the same system, optionally docking and refuelling on arrival.

Reused by other actors via `Call(NavigateState(...), then=...)`. It does a single hop; multi-hop routes (needed when
the destination is out of fuel range) are TravelTo's (actors/travel.py).

Flight mode: the hop flies in `flight_mode` (CRUISE unless asked). The ship's mode persists across navigates, so
before navigating the hop sets it (PATCH nav, its own step) unless the ship is known to be in that mode already:
`ship_mode` is the ship's mode as last seen (from the caller, the orbit response or reconcile's GET); unknown counts
as different, so a hop never flies in a mode left behind by an earlier trip. Setting the mode is idempotent, and
reconcile re-reads it from the ship, so a crash between setting it and navigating just sets it again or skips ahead.

Cargo fuel (planned by TravelTo): on arrival, after any market refuel, the hop may buy FUEL into the hold until it
holds `buy_fuel_to` units (reading the market once for FUEL's trade volume, then one purchase per step), or move FUEL
from the hold into the tank until the hold is down to `cargo_fuel_to` units (one `refuel(fromCargo=True)` of whole
units). Both targets are absolute counts of FUEL in the hold, so a step repeated after a crash, or reconcile's fresh
read of the cargo, never buys or moves twice. A hop never does both (FUEL is bought where it is sold and moved where
it is not).
"""
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import model_validator

from actors.routing import FUEL_UNIT
from runtime.actor import Actor, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, Status
from runtime.writeback import note_market, note_response, note_ship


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
    flight_mode: str = "CRUISE"  # CRUISE or DRIFT (BURN and STEALTH work too, but no planner uses them)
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


async def orbit(s: NavigateState, ctx: StepContext) -> Outcome:
    if s.location == s.dest:
        return _after_arrival(s)
    if s.nav_status != "IN_ORBIT":
        result = await ctx.api.fleet.orbit(s.ship)
        note_response(ctx, s.ship, result)
        nav = result.nav
        s.nav_status, s.location, s.ship_mode = nav.status, nav.waypointSymbol, nav.flightMode
        if s.location == s.dest:
            return _after_arrival(s)
    return _before_navigate(s)


async def set_mode(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.set_flight_mode(s.ship, s.flight_mode)
    note_response(ctx, s.ship, result)
    s.ship_mode = result.nav.flightMode
    return NavigatePhase.NAVIGATE


async def navigate(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.navigate(s.ship, s.dest)
    note_response(ctx, s.ship, result)
    s.nav_status, s.ship_mode = result.nav.status, result.nav.flightMode
    s.arrival = result.nav.route.arrival
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    s.busy_until = s.arrival  # the runner sleeps until then; no polling
    return NavigatePhase.ARRIVE


async def arrive(s: NavigateState, ctx: StepContext) -> Outcome:
    s.nav_status, s.location = "IN_ORBIT", s.dest
    return _after_arrival(s)


async def dock(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.dock(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status, s.location = result.nav.status, result.nav.waypointSymbol
    return _after_dock(s)


async def refuel(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.refuel(s.ship)
    note_response(ctx, s.ship, result)
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    return _after_dock(s)


async def fuel_market(s: NavigateState, ctx: StepContext) -> Outcome:
    market = await ctx.api.systems.get_market(s.dest.rsplit("-", 1)[0], s.dest)
    note_market(ctx, s.dest.rsplit("-", 1)[0], market)
    fuel = next((g for g in market.tradeGoods or [] if g.symbol == "FUEL"), None)
    if fuel is None:
        raise RuntimeError(f"{s.dest} shows no FUEL price with the ship there")
    s.fuel_trade_volume = fuel.tradeVolume
    return _after_dock(s)


async def buy_fuel(s: NavigateState, ctx: StepContext) -> Outcome:
    if s.cargo_fuel is None:  # only after a restart, and reconcile reads the cargo: not expected
        raise RuntimeError("the FUEL in the hold is unknown")
    units = min(s.buy_fuel_to - s.cargo_fuel, s.fuel_trade_volume)
    result = await ctx.api.fleet.purchase(s.ship, "FUEL", units)
    note_response(ctx, s.ship, result)
    s.cargo_fuel = cargo_fuel(result.cargo)
    return _after_dock(s)


async def refuel_from_cargo(s: NavigateState, ctx: StepContext) -> Outcome:
    if s.cargo_fuel is None:
        raise RuntimeError("the FUEL in the hold is unknown")
    units = s.cargo_fuel - s.cargo_fuel_to
    result = await ctx.api.fleet.refuel(s.ship, units=units * FUEL_UNIT, from_cargo=True)
    note_response(ctx, s.ship, result)
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    s.cargo_fuel = s.cargo_fuel - units if result.cargo is None else cargo_fuel(result.cargo)
    return _after_dock(s)


class NavigateTo(Actor[NavigateState]):
    State = NavigateState
    steps = {
        NavigatePhase.ORBIT: orbit,
        NavigatePhase.MODE: set_mode,
        NavigatePhase.NAVIGATE: navigate,
        NavigatePhase.ARRIVE: arrive,
        NavigatePhase.DOCK: dock,
        NavigatePhase.REFUEL: refuel,
        NavigatePhase.FUEL_MARKET: fuel_market,
        NavigatePhase.BUY_FUEL: buy_fuel,
        NavigatePhase.CARGO_REFUEL: refuel_from_cargo,
    }

    @staticmethod
    async def reconcile(s: NavigateState, ctx: StepContext) -> None:
        """Re-derive the phase from the ship's real state (one GET)."""
        ship = await ctx.api.fleet.get_ship(s.ship)
        note_ship(ctx, ship)
        nav = ship.nav
        s.nav_status, s.location, s.ship_mode = nav.status, nav.waypointSymbol, nav.flightMode
        s.fuel, s.fuel_capacity = ship.fuel.current, ship.fuel.capacity
        s.cargo_fuel = cargo_fuel(ship.cargo)
        if nav.status == "IN_TRANSIT":
            s.arrival = nav.route.arrival
            s.busy_until = nav.route.arrival
            # Heading to dest: just wait. Heading elsewhere: wait, then route from there.
            s.phase = NavigatePhase.ARRIVE if nav.route.destination.symbol == s.dest else NavigatePhase.ORBIT
            return
        if s.location != s.dest:
            s.phase = _before_navigate(s) if nav.status == "IN_ORBIT" else NavigatePhase.ORBIT
            return
        nxt = _after_arrival(s)
        if nxt is None:
            s.status = Status.DONE
        else:
            s.phase = nxt
