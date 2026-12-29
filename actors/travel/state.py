"""TravelTo's state."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Literal

from actors.navigate import NavigateState
from actors.routing import Hop
from actors.travel.broke import mode_within_fuel
from actors.travel.trading import TradingTrip
from client.errors import INSUFFICIENT_FUEL
from runtime.actor import Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, ChildFailed, Status

MAX_HOP_FAILURES = 2  # failed hops a trip replans around before it gives up


# How old a cached answer may be for what rarely changes: waypoint coordinates and traits, whether a market sells fuel.
STATIC_MAX_AGE = timedelta(days=1)
# Waypoint lists a trip or a probe leg plans from (coordinates, types, traits: not whether a gate is built).
WAYPOINTS_MAX_AGE = timedelta(days=7)


class NoRouteError(Exception):
    """No sequence of hops and refuels reaches the destination. Permanent: retrying cannot help."""


class TravelPhase(StrEnum):
    SHIP = "SHIP"  # fetch the ship
    WAYPOINTS = "WAYPOINTS"  # read it, fetch the waypoints
    PLAN = "PLAN"  # read them, plan (or go read markets)
    MARKET = "MARKET"  # fetch the next market
    MARKET_READ = "MARKET_READ"  # read it
    HOP = "HOP"  # the sequence's NEXT: fly the hop at the cursor
    NEXT = "NEXT"  # the sequence's DONE: take in the hop flown
    REPLAN = "REPLAN"  # fetch the ship again
    REPLANNED = "REPLANNED"  # read it, plan again
    JOURNEYED = "JOURNEYED"  # a Journey to another system (allow_jump) is done
    STOPPED = "STOPPED"  # trading at a stop (`trade`) is done
    UNLOADED = "UNLOADED"  # what the destination did not take is sold


class TravelState(TradingTrip):
    NEXT_PHASE: ClassVar[str] = TravelPhase.HOP
    DONE_PHASE: ClassVar[str] = TravelPhase.NEXT
    KEEP_RESULTS: ClassVar[bool] = False

    kind: Literal["travel"] = "travel"
    phase: TravelPhase = TravelPhase.SHIP

    ship: str
    dest: str
    dock: bool = True  # dock at the destination
    keep_escape_fuel: bool = True  # arrive with the fuel to cruise on to a fuel station; False for one-way trips
    drift_escape: bool = False  # where no CRUISE escape fits (tank or hold), arrive with the fuel to DRIFT out
    allow_drift: bool = True  # plan DRIFT hops when no route without them exists
    allow_burn: bool = False  # plan BURN hops: the fastest route, refuelling more often (BURN formulas checked live)
    use_cargo_fuel: bool = True  # carry FUEL in the hold to refuel from where no fuel is sold
    time_value: float | None = None  # credits per second of the ship's time: rank routes by credits (None: by time)
    fuel_price: float | None = None  # credits per FUEL unit for that; None: the cheapest cached, set when planning
    allow_jump: bool = False  # a `dest` in another system: go through the gates (a Journey) instead of failing
    jumps_next: bool = False  # a Journey's leg to the gate: the jump that follows reads the ship
    via: list[str] = []  # with allow_jump: the gates to jump to in turn (several jumps); []: one jump

    # The ship, as last seen. `location` is where it is, or where it is going while `arrival` is in the future.
    system: str | None = None
    nav_status: str | None = None
    location: str | None = None
    arrival: datetime | None = None
    fuel: int | None = None
    fuel_capacity: int | None = None
    speed: int | None = None
    written_back: bool = False  # the plan comes from the cached ship (look.py), not from a read
    flight_mode: str | None = None
    cargo_room: int = 0  # free units in the hold
    cargo_fuel: int = 0  # FUEL units in the hold

    # The system.
    coords: dict[str, tuple[int, int]] | None = None
    marketplaces: list[str] = []  # nearest the destination first
    market_cursor: int = 0  # next marketplace to read
    fuel_stations: list[str] = []  # marketplaces read so far that sell fuel
    markets_read: bool = False

    # The plan.
    origin: str | None = None  # where the current plan starts
    hops: list[Hop] | None = None  # the steps; `cursor` (SequenceBase) is the hop to fly next
    planned_seconds: int | None = None  # flight time of the current plan
    arrival_fuel: int | None = None  # fuel the current plan arrives with
    escape: str | None = None  # how the ship can leave the destination: CRUISE, CARGO_FUEL, DRIFT (or NONE kept)
    escape_cargo: int = 0  # FUEL units the plan keeps in the hold for leaving (escape CARGO_FUEL)
    replans: int = 0
    hop_failures: int = 0  # failed hops replanned around
    broke: bool = False  # a refuel could not be paid: later hops fly in a mode the tank covers

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    # --- the sequence of hops ---

    def step_count(self) -> int:
        return len(self.hops or [])

    def before_step(self, ctx: StepContext) -> Outcome:
        if self.arrival is not None and self.arrival > ctx.clock.now():
            self.busy_until, self.arrival = self.arrival, None  # wait for the current flight to land, then fly on
            return TravelPhase.HOP
        self.arrival = None
        return self.stop_call()

    def build_step(self, index: int) -> BaseState:
        step = self.hops[index]
        last = index == len(self.hops) - 1
        mode = step.mode
        if self.broke and self.fuel is not None:
            mode = mode_within_fuel(step, self.coords[self.location], self.coords[step.waypoint], self.fuel,
                                    self.fuel_capacity)
        return NavigateState(ship=self.ship, dest=step.waypoint, refuel=step.refuel,
                             dock=step.docks or (last and self.dock), flight_mode=mode,
                             nav_status=self.nav_status, location=self.location, fuel=self.fuel,
                             fuel_capacity=self.fuel_capacity, ship_mode=self.flight_mode, cargo_fuel=self.cargo_fuel,
                             buy_fuel_to=self.cargo_fuel + step.buy_fuel if step.buy_fuel else None,
                             cargo_fuel_to=max(0, self.cargo_fuel - step.cargo_refuel) if step.cargo_refuel else None)

    def step_done(self, done: BaseState) -> None:
        """What the hop learnt about the ship, for the next hop."""
        self.nav_status, self.location, self.flight_mode = done.nav_status, done.location, done.ship_mode
        self.broke = self.broke or done.unpaid
        if done.fuel is not None:
            self.fuel = done.fuel
        if done.cargo_fuel is not None:
            self.cargo_room -= done.cargo_fuel - self.cargo_fuel
            self.cargo_fuel = done.cargo_fuel

    def step_failed(self, failed: BaseState) -> Outcome:
        """Replan around a hop that failed for lack of fuel or after its retries, or any hop planned from the cached
        ship (it may have been wrong), at most MAX_HOP_FAILURES times."""
        recoverable = failed.status is Status.FAILED and (self.written_back or failed.error_code == INSUFFICIENT_FUEL
                                                          or not failed.failed_permanently)
        if not recoverable or self.hop_failures >= MAX_HOP_FAILURES:
            raise ChildFailed(f"hop to {failed.dest} failed: {failed.last_error}")
        self.hop_failures += 1
        return TravelPhase.REPLAN
