"""
NavigateTo: get a ship to a waypoint in the same system, optionally docking and refuelling on arrival.

Reused by other actors via `Call(NavigateState(...), then=...)`. It does a single hop; multi-hop routes (needed when
the destination is out of fuel range) are TravelTo's (actors/travel.py).

Flight mode: the hop flies in `flight_mode` (CRUISE unless asked). The ship's mode persists across navigates, so
before navigating the hop sets it (PATCH nav, its own step) unless the ship is known to be in that mode already:
`ship_mode` is the ship's mode as last seen (from the caller, the orbit response or reconcile's GET); unknown counts
as different, so a hop never flies in a mode left behind by an earlier trip. Setting the mode is idempotent, and
reconcile re-reads it from the ship, so a crash between setting it and navigating just sets it again or skips ahead.
"""
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import model_validator

from runtime.actor import Actor, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, Status


class NavigatePhase(StrEnum):
    ORBIT = "ORBIT"
    MODE = "MODE"  # set the flight mode
    NAVIGATE = "NAVIGATE"
    ARRIVE = "ARRIVE"
    DOCK = "DOCK"
    REFUEL = "REFUEL"


class NavigateState(BaseState):
    kind: Literal["navigate"] = "navigate"
    phase: NavigatePhase = NavigatePhase.ORBIT

    ship: str
    dest: str
    dock: bool = True
    refuel: bool = False  # implies dock
    flight_mode: str = "CRUISE"  # CRUISE or DRIFT (BURN and STEALTH work too, but no planner uses them)

    # What we last knew about the ship. A caller that already knows can fill these in to save calls.
    nav_status: str | None = None  # DOCKED / IN_ORBIT / IN_TRANSIT
    location: str | None = None
    fuel: int | None = None
    fuel_capacity: int | None = None
    arrival: datetime | None = None
    ship_mode: str | None = None  # the ship's flight mode; None: unknown

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    @model_validator(mode="after")
    def _refuel_needs_dock(self) -> "NavigateState":
        if self.refuel:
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
    return None


async def orbit(s: NavigateState, ctx: StepContext) -> Outcome:
    if s.location == s.dest:
        return _after_arrival(s)
    if s.nav_status != "IN_ORBIT":
        nav = (await ctx.api.fleet.orbit(s.ship)).nav
        s.nav_status, s.location, s.ship_mode = nav.status, nav.waypointSymbol, nav.flightMode
        if s.location == s.dest:
            return _after_arrival(s)
    return _before_navigate(s)


async def set_mode(s: NavigateState, ctx: StepContext) -> Outcome:
    nav = (await ctx.api.fleet.set_flight_mode(s.ship, s.flight_mode)).nav
    s.ship_mode = nav.flightMode
    return NavigatePhase.NAVIGATE


async def navigate(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.navigate(s.ship, s.dest)
    s.nav_status, s.ship_mode = result.nav.status, result.nav.flightMode
    s.arrival = result.nav.route.arrival
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    s.busy_until = s.arrival  # the runner sleeps until then; no polling
    return NavigatePhase.ARRIVE


async def arrive(s: NavigateState, ctx: StepContext) -> Outcome:
    s.nav_status, s.location = "IN_ORBIT", s.dest
    return _after_arrival(s)


async def dock(s: NavigateState, ctx: StepContext) -> Outcome:
    nav = (await ctx.api.fleet.dock(s.ship)).nav
    s.nav_status, s.location = nav.status, nav.waypointSymbol
    return _after_dock(s)


async def refuel(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.refuel(s.ship)
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    return None


class NavigateTo(Actor[NavigateState]):
    State = NavigateState
    steps = {
        NavigatePhase.ORBIT: orbit,
        NavigatePhase.MODE: set_mode,
        NavigatePhase.NAVIGATE: navigate,
        NavigatePhase.ARRIVE: arrive,
        NavigatePhase.DOCK: dock,
        NavigatePhase.REFUEL: refuel,
    }

    @staticmethod
    async def reconcile(s: NavigateState, ctx: StepContext) -> None:
        """Re-derive the phase from the ship's real state (one GET)."""
        ship = await ctx.api.fleet.get_ship(s.ship)
        nav = ship.nav
        s.nav_status, s.location, s.ship_mode = nav.status, nav.waypointSymbol, nav.flightMode
        s.fuel, s.fuel_capacity = ship.fuel.current, ship.fuel.capacity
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
