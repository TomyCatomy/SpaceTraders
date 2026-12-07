"""
TravelTo: get a ship to any waypoint of its current system, refuelling on the way when one tank is not enough.

1. Gather, each through a fetch sub-actor (actors/fetch.py; one API call each without a cache): the ship (position,
   fuel, tank, engine speed, flight mode; always fresh); the system's waypoints (all pages, 20 per request; its traits
   show the marketplaces). Markets are read only as far as the plan needs them, one per `Call` (cursor on the state),
   nearest the destination first: a market sells fuel if FUEL is in its `exports` or `exchange`. Waypoints and
   markets accept cached answers up to STATIC_MAX_AGE old.
2. Plan (actors/routing.py): Dijkstra over (waypoint, fuel), CRUISE first, DRIFT only when no CRUISE-only route
   exists (`allow_drift`). With `use_cargo_fuel` (default) the hold carries FUEL: bought at the first fuel station of
   the route, as much as the rest of the trip moves into the tank where no fuel is sold plus a top-up on arrival,
   within the hold's free room. With `keep_escape_fuel` (default) the ship must arrive with the escape reserve: enough
   fuel to cruise from the destination to its nearest fuel station (0 where fuel is sold), so it is never stranded
   there. The fastest CRUISE route ignoring fuel is optimal as is when it fits the fuel on board and keeps the
   reserve; deciding that may need markets: none when the arrival fuel reaches a known fuel station, else the next
   nearest market until it does, or until it is clear that it cannot (then all markets, for a full plan). No route:
   NoRouteError, which this actor treats as permanent.
3. Execute: TravelTo is a SequenceActor (`SequenceBase`, actors/sequence.py) whose steps are the route's hops: each
   is a `Call(NavigateState(...))` (`build_step`) and the cursor advances when it returns. A hop flies in its
   planned flight mode (NavigateTo sets the ship's mode when it differs), docks only where the plan refuels, buys
   FUEL or refuels from cargo (as absolute targets for the FUEL in the hold, so a repeat after a crash never buys
   twice); the last hop docks if `dock`. What the previous hop learnt about the ship
   (status, position, fuel, flight mode, FUEL in the hold) is passed on, so no hop re-reads the ship.

A hop that fails is replanned from a fresh read of the ship (REPLAN), when replanning can help: the hop failed for
lack of fuel (4203: the plan's fuel was stale), or it failed only after exhausting its retries on temporary errors.
At most MAX_HOP_FAILURES such replans per trip; any other failed hop fails the trip.

Reconcile (after a restart or a failed step, once a route exists): re-read the ship and replan from where it really
is (or will be, if in transit) with the fuel it really has. By optimality the replanned route is the rest of the old
one when the ship is on it, so this both resynchronises the cursor and recovers from the ship being off-route.
"""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Literal

from actors.fetch import FetchMarketState, FetchShipState, FetchWaypointsState
from actors.navigate import NavigateState, cargo_fuel
from actors.routing import PLANNED_MODES, Hop, Route, distance, escape_fuel, fuel_cost, plan_route
from actors.sequence import SequenceBase, sequence_done_step, sequence_next
from client.errors import INSUFFICIENT_FUEL, is_permanent_error
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, ChildFailed, Status, finished_sub
from runtime.writeback import note_ship

MAX_HOP_FAILURES = 2  # failed hops a trip replans around before it gives up
# How old a cached answer may be for what rarely changes: waypoint coordinates and traits, whether a market sells fuel.
STATIC_MAX_AGE = timedelta(days=1)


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


class TravelState(SequenceBase):
    NEXT_PHASE: ClassVar[str] = TravelPhase.HOP
    DONE_PHASE: ClassVar[str] = TravelPhase.NEXT
    KEEP_RESULTS: ClassVar[bool] = False

    kind: Literal["travel"] = "travel"
    phase: TravelPhase = TravelPhase.SHIP

    ship: str
    dest: str
    dock: bool = True  # dock at the destination
    keep_escape_fuel: bool = True  # arrive with the fuel to cruise on to a fuel station; False for one-way trips
    allow_drift: bool = True  # plan DRIFT hops when no CRUISE-only route exists
    use_cargo_fuel: bool = True  # carry FUEL in the hold to refuel from where no fuel is sold

    # The ship, as last seen. `location` is where it is, or where it is going while `arrival` is in the future.
    system: str | None = None
    nav_status: str | None = None
    location: str | None = None
    arrival: datetime | None = None
    fuel: int | None = None
    fuel_capacity: int | None = None
    speed: int | None = None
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
    replans: int = 0
    hop_failures: int = 0  # failed hops replanned around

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
        return None

    def build_step(self, index: int) -> BaseState:
        step = self.hops[index]
        last = index == len(self.hops) - 1
        return NavigateState(ship=self.ship, dest=step.waypoint, refuel=step.refuel,
                             dock=step.docks or (last and self.dock), flight_mode=step.mode,
                             nav_status=self.nav_status, location=self.location, fuel=self.fuel,
                             fuel_capacity=self.fuel_capacity, ship_mode=self.flight_mode, cargo_fuel=self.cargo_fuel,
                             buy_fuel_to=self.cargo_fuel + step.buy_fuel if step.buy_fuel else None,
                             cargo_fuel_to=self.cargo_fuel - step.cargo_refuel if step.cargo_refuel else None)

    def step_done(self, done: BaseState) -> None:
        """What the hop learnt about the ship, for the next hop."""
        self.nav_status, self.location, self.flight_mode = done.nav_status, done.location, done.ship_mode
        if done.fuel is not None:
            self.fuel = done.fuel
        if done.cargo_fuel is not None:
            self.cargo_room -= done.cargo_fuel - self.cargo_fuel
            self.cargo_fuel = done.cargo_fuel

    def step_failed(self, failed: BaseState) -> Outcome:
        """Replan around a hop that failed for lack of fuel or after its retries, at most MAX_HOP_FAILURES times."""
        recoverable = failed.status is Status.FAILED and (failed.error_code == INSUFFICIENT_FUEL
                                                           or not failed.failed_permanently)
        if not recoverable or self.hop_failures >= MAX_HOP_FAILURES:
            raise ChildFailed(f"hop to {failed.dest} failed: {failed.last_error}")
        self.hop_failures += 1
        return TravelPhase.REPLAN


def _plan(s: TravelState) -> Outcome:
    """Plan from the ship's position, reading (more) markets first if fuel stops or the escape reserve need them."""
    common = dict(coords=s.coords, start=s.location, dest=s.dest, fuel=s.fuel, fuel_capacity=s.fuel_capacity,
                  speed=s.speed)
    if s.dest not in s.coords:
        raise NoRouteError(f"{s.dest} is not a waypoint of {s.system}")
    route = plan_route(**common, ignore_fuel=True)
    if route is None:
        raise NoRouteError(f"{s.location} or {s.dest} is not a waypoint of {s.system}")
    if s.fuel_capacity > 0 and s.location != s.dest:
        fits = route.fuel <= s.fuel
        if fits and s.keep_escape_fuel:
            fits = _keeps_reserve(s, s.fuel - route.fuel)
            if fits is None:
                return TravelPhase.MARKET  # the next market may settle it
        if not fits:
            if not s.markets_read:
                return TravelPhase.MARKET
            route = _plan_with_fuel(s, common)
    # An empty route still runs one hop to the ship's own position, so that it docks if asked.
    s.origin, s.hops, s.cursor = s.location, route.hops or [Hop(waypoint=s.dest)], 0
    s.planned_seconds = route.seconds
    s.arrival_fuel = route.arrival_fuel(s.fuel, s.fuel_capacity)
    return TravelPhase.HOP


def _keeps_reserve(s: TravelState, arrival: int) -> bool | None:
    """
    Whether arriving with `arrival` fuel keeps the escape reserve, from the markets read so far; None if a market not
    read yet (the destination's own, or one within `arrival`) could change the answer.
    """
    if s.markets_read:
        return arrival >= escape_fuel(s.coords, s.dest, s.fuel_stations, s.fuel_capacity)
    unread = s.marketplaces[s.market_cursor:]
    if s.dest in s.fuel_stations or any(_cruise_fuel(s, w) <= arrival for w in s.fuel_stations):
        return True
    if s.dest in unread or any(_cruise_fuel(s, w) <= arrival for w in unread):
        return None
    return False


def _cruise_fuel(s: TravelState, waypoint: str) -> int:
    return fuel_cost(distance(s.coords[s.dest], s.coords[waypoint]))


def _plan_with_fuel(s: TravelState, common: dict) -> Route:
    """The full plan, knowing every fuel station: fuel stops, the escape reserve and, if allowed, DRIFT."""
    reserve = escape_fuel(s.coords, s.dest, s.fuel_stations, s.fuel_capacity) if s.keep_escape_fuel else 0
    if reserve > s.fuel_capacity:
        raise NoRouteError(f"{s.dest} is {reserve} fuel from the nearest fuel station, more than the tank "
                           f"({s.fuel_capacity}): the ship could not leave it in CRUISE. Pass keep_escape_fuel=False "
                           f"to go anyway")
    modes = PLANNED_MODES if s.allow_drift else ("CRUISE",)
    cargo = dict(cargo_fuel=s.cargo_fuel, cargo_room=s.cargo_room) if s.use_cargo_fuel else {}
    route = plan_route(**common, fuel_stations=s.fuel_stations, arrival_fuel=reserve, modes=modes, **cargo)
    if route is None:
        kept = f", keeping {reserve} fuel to leave it again" if reserve else ""
        raise NoRouteError(f"{s.dest} is out of reach from {s.location} with {s.fuel}/{s.fuel_capacity} fuel "
                           f"in {' or '.join(modes)}{kept}; fuel is sold at {s.fuel_stations}")
    return route


def _see_ship(s: TravelState, ship) -> None:
    """Take the ship's position and fuel from a fresh read. In transit, plan from where it is going; the next hop
    waits for the arrival."""
    nav = ship.nav
    s.system, s.nav_status, s.location, s.arrival = nav.systemSymbol, nav.status, nav.waypointSymbol, None
    s.fuel, s.fuel_capacity, s.speed = ship.fuel.current, ship.fuel.capacity, ship.engine.speed
    s.flight_mode = nav.flightMode
    s.cargo_room, s.cargo_fuel = ship.cargo.capacity - ship.cargo.units, cargo_fuel(ship.cargo)
    if nav.status == "IN_TRANSIT":
        s.nav_status, s.location, s.arrival = "IN_ORBIT", nav.route.destination.symbol, nav.route.arrival


async def fetch_ship(s: TravelState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=TravelPhase.WAYPOINTS)


async def fetch_waypoints(s: TravelState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    if not s.dest.startswith(f"{s.system}-"):
        raise NoRouteError(f"{s.dest} is not in the ship's system {s.system}; TravelTo does not jump or warp")
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=TravelPhase.PLAN)


async def read_waypoints(s: TravelState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.coords = {w.symbol: (w.x, w.y) for w in waypoints}
    markets = [w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or [])]
    here = s.coords.get(s.dest)
    s.marketplaces = sorted(markets, key=lambda w: (0.0 if here is None else distance(here, s.coords[w]), w))
    s.markets_read = not s.marketplaces
    return _plan(s)


async def fetch_market(s: TravelState, ctx: StepContext) -> Outcome:
    order = FetchMarketState(system=s.system, waypoint=s.marketplaces[s.market_cursor], max_age=STATIC_MAX_AGE)
    return Call(order, then=TravelPhase.MARKET_READ)


async def read_market(s: TravelState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    market = fetched.result
    if any(item.symbol == "FUEL" for item in [*market.exports, *market.exchange]):  # imports are not for sale
        s.fuel_stations.append(fetched.waypoint)
    s.market_cursor += 1
    s.markets_read = s.market_cursor >= len(s.marketplaces)
    return _plan(s)


async def replan(s: TravelState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=TravelPhase.REPLANNED)


async def replanned(s: TravelState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    s.replans += 1
    return _plan(s)


class TravelTo(Actor[TravelState]):
    State = TravelState
    steps = {
        TravelPhase.SHIP: fetch_ship,
        TravelPhase.WAYPOINTS: fetch_waypoints,
        TravelPhase.PLAN: read_waypoints,
        TravelPhase.MARKET: fetch_market,
        TravelPhase.MARKET_READ: read_market,
        TravelPhase.HOP: sequence_next,
        TravelPhase.NEXT: sequence_done_step,
        TravelPhase.REPLAN: replan,
        TravelPhase.REPLANNED: replanned,
    }

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, NoRouteError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: TravelState, ctx: StepContext) -> None:
        """
        Before a route exists the steps only read, and nothing but this actor moves the ship (it holds the lease), so
        there is nothing to fix. A finished sub-actor (hop or fetch) waiting to be consumed is the truth already.
        Otherwise (between hops) re-read the ship and replan from where it really is. This is a direct GET: reconcile
        cannot `Call` a fetch actor.
        """
        if s.hops is None or s.sub is not None:
            return
        ship = await ctx.api.fleet.get_ship(s.ship)
        note_ship(ctx, ship)
        _see_ship(s, ship)
        if s.location not in {s.origin, *(h.waypoint for h in s.hops)}:
            s.replans += 1  # off the planned route (counted for observability; the replan is the same either way)
        s.phase = _plan(s)
