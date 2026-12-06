"""
Fetch actors: read one thing from the game (a ship, all our ships, a system's waypoints, a market, our agent) as a
sub-actor.

    return Call(FetchShipState(ship=s.ship), then=Phase.SAW_SHIP)
    ...
    ship = finished_sub(s, FetchShipState).result   # models.fleet.ship.Ship

Callers say how stale an answer they accept with `max_age`: None (the default) asks for the server's current answer;
a timedelta accepts a cached answer fetched at most that long ago. Use None for anything that changes under us
(ship position, fuel, cargo, credits) and a long age for what rarely changes (waypoint coordinates and traits).

The cache hook is `StepContext.cache` (protocol and contract: runtime/fetch_cache.py). With no cache set, every
fetch makes exactly one API call. Once the cache exists it is set on the context and every fetch actor consults and
fills it in `_from_cache()` / `_fetched()` below, before and after its API call; callers do not change. The result
lives in the caller's persisted state (in `sub`) only until the caller's `then` step consumes it.

Fetch actors only read, so they claim nothing and need no reconcile: after a crash the fetch simply runs again.
"""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from models.agents.agent import Agent
from models.fleet.ship import Ship
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.actor import Actor, Outcome, StepContext
from runtime.state import BaseState


class FetchPhase(StrEnum):
    FETCH = "FETCH"


class FetchState(BaseState):
    """Base of every fetch state. Subclasses declare `kind`, their request fields and a typed `result`."""
    phase: FetchPhase = FetchPhase.FETCH

    max_age: timedelta | None = None  # None: ask the server; else accept a cached answer at most this old
    result: Any = None  # set when done; subclasses narrow the type
    fetched_at: datetime | None = None  # when `result` was read from the API (clock time), cached or not
    from_cache: bool = False


class FetchShipState(FetchState):
    kind: Literal["fetch_ship"] = "fetch_ship"
    ship: str
    result: Ship | None = None


class FetchShipsState(FetchState):
    """Every ship of the agent (all pages; 20 per request)."""
    kind: Literal["fetch_ships"] = "fetch_ships"
    result: list[Ship] | None = None


class FetchWaypointsState(FetchState):
    """Every waypoint of a system (all pages; 20 per request)."""
    kind: Literal["fetch_waypoints"] = "fetch_waypoints"
    system: str
    result: list[Waypoint] | None = None


class FetchMarketState(FetchState):
    """A market. Trade goods and prices are only included while one of our ships is at the waypoint."""
    kind: Literal["fetch_market"] = "fetch_market"
    system: str
    waypoint: str
    result: Market | None = None


class FetchAgentState(FetchState):
    kind: Literal["fetch_agent"] = "fetch_agent"
    result: Agent | None = None


# --- the cache hook (see runtime/fetch_cache.py) -----------------------------------------------------------------

def _from_cache(s: FetchState, ctx: StepContext) -> bool:
    """Take the answer from the cache if there is one young enough for `s.max_age`."""
    if s.max_age is None or ctx.cache is None:
        return False
    hit = ctx.cache.lookup(s)
    if hit is None:
        return False
    result, fetched_at = hit
    if ctx.clock.now() - fetched_at > s.max_age:
        return False
    s.result, s.fetched_at, s.from_cache = result, fetched_at, True
    return True


def _fetched(s: FetchState, ctx: StepContext) -> Outcome:
    """`s.result` was just read from the API: timestamp it and hand it to the cache. Ends the fetch."""
    s.fetched_at, s.from_cache = ctx.clock.now(), False
    if ctx.cache is not None:
        ctx.cache.store(s)
    return None


# --- steps: at most one API call each ----------------------------------------------------------------------------

async def fetch_ship(s: FetchShipState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.fleet.get_ship(s.ship)
    return _fetched(s, ctx)


async def fetch_ships(s: FetchShipsState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    # One call that fetches every page (idempotent GETs, so a crash part-way just repeats them).
    s.result = await ctx.api.fleet.get_ships(limit=20)
    return _fetched(s, ctx)


async def fetch_waypoints(s: FetchWaypointsState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    # One call that fetches every page (idempotent GETs, so a crash part-way just repeats them).
    s.result = await ctx.api.systems.list_waypoints(s.system, limit=20)
    return _fetched(s, ctx)


async def fetch_market(s: FetchMarketState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.systems.get_market(s.system, s.waypoint)
    return _fetched(s, ctx)


async def fetch_agent(s: FetchAgentState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.agent.get_my_agent()
    return _fetched(s, ctx)


class FetchShip(Actor[FetchShipState]):
    State = FetchShipState
    steps = {FetchPhase.FETCH: fetch_ship}


class FetchShips(Actor[FetchShipsState]):
    State = FetchShipsState
    steps = {FetchPhase.FETCH: fetch_ships}


class FetchWaypoints(Actor[FetchWaypointsState]):
    State = FetchWaypointsState
    steps = {FetchPhase.FETCH: fetch_waypoints}


class FetchMarket(Actor[FetchMarketState]):
    State = FetchMarketState
    steps = {FetchPhase.FETCH: fetch_market}


class FetchAgent(Actor[FetchAgentState]):
    State = FetchAgentState
    steps = {FetchPhase.FETCH: fetch_agent}
