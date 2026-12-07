"""
Fetch actors: read one thing from the game (a ship, a system's waypoints, a market, a shipyard, our agent, our
contracts) as a sub-actor.

    return Call(FetchShipState(ship=s.ship), then=Phase.SAW_SHIP)
    ...
    ship = finished_sub(s, FetchShipState).result   # models.fleet.ship.Ship

Callers say how stale an answer they accept with `max_age`: None (the default) asks for the server's current answer;
a timedelta accepts a cached answer fetched at most that long ago. Use None for anything that changes under us
(ship position, fuel, cargo, credits) and a long age for what rarely changes (waypoint coordinates and traits).

The cache hook is `StepContext.cache` (protocol and contract: runtime/fetch_cache.py). With no cache set, every
fetch makes exactly one API call. With a cache set on the context (`SqlFetchCache`, runtime/cache.py) every fetch
actor consults and fills it in `_from_cache()` / `_fetched()` below, before and after its API call; callers do not
change. The result lives in the caller's persisted state (in `sub`) only until the caller's `then` step consumes it.

Fetch actors only read, so they claim nothing and need no reconcile: after a crash the fetch simply runs again.
"""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import Ship
from models.systems.market import Market
from models.systems.shipyard import Shipyard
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

    def _took_cached(self) -> None:
        """Called once `result` was set from a cache hit; list fetches complete their bookkeeping here."""


class FetchListState(FetchState):
    """
    Base of list fetches (every page of a paginated query). The cache answers a list fetch only from a complete
    snapshot of the same query (runtime/fetch_cache.py), so a cached answer is always every item there is.
    """
    max_count: int | None = None  # stop after this many items (None: all of them)
    total: int | None = None  # how many items the query has (`meta.total`; the snapshot's size when cached)
    complete: bool = False  # `result` holds every item of the query (it was not cut short by max_count)

    def _took_cached(self) -> None:
        # The cache returns the whole snapshot; asking for more than exist simply gets all of them.
        self.total = len(self.result)
        if self.max_count is not None:
            self.result = self.result[:self.max_count]
        self.complete = len(self.result) >= self.total

    def _count(self) -> int:
        return -1 if self.max_count is None else self.max_count

    def _read(self, items: list, total: int) -> None:
        self.result, self.total, self.complete = items, total, len(items) >= total


class FetchShipState(FetchState):
    kind: Literal["fetch_ship"] = "fetch_ship"
    ship: str
    result: Ship | None = None


class FetchShipsState(FetchListState):
    """All our ships (every page; 20 per request)."""
    kind: Literal["fetch_ships"] = "fetch_ships"
    result: list[Ship] | None = None


class FetchWaypointsState(FetchListState):
    """The waypoints of a system (every page; 20 per request), optionally only those with the trait `traits`."""
    kind: Literal["fetch_waypoints"] = "fetch_waypoints"
    system: str
    traits: str | None = None  # e.g. "MARKETPLACE"
    result: list[Waypoint] | None = None


class FetchMarketState(FetchState):
    """A market. Trade goods and prices are only included while one of our ships is at the waypoint."""
    kind: Literal["fetch_market"] = "fetch_market"
    system: str
    waypoint: str
    result: Market | None = None


class FetchShipyardState(FetchState):
    """A shipyard. `shipTypes` always; `ships` (prices and specs) only while one of our ships is at the waypoint."""
    kind: Literal["fetch_shipyard"] = "fetch_shipyard"
    system: str
    waypoint: str
    result: Shipyard | None = None


class FetchAgentState(FetchState):
    kind: Literal["fetch_agent"] = "fetch_agent"
    result: Agent | None = None


class FetchContractState(FetchState):
    """One of our contracts. The SQL cache answers a `max_age` read from the last full contract it saw: a read, or an
    accept / deliver / fulfill / negotiate response (write-back). Use None where it may have changed unseen.
    """
    kind: Literal["fetch_contract"] = "fetch_contract"
    contract_id: str
    result: Contract | None = None


class FetchContractsState(FetchState):
    """All our contracts (every page). Never answered by the cache (contracts appear unseen); its items are stored."""
    kind: Literal["fetch_contracts"] = "fetch_contracts"
    result: list[Contract] | None = None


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
    s._took_cached()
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


async def fetch_waypoints(s: FetchWaypointsState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    # One call that fetches every page (idempotent GETs, so a crash part-way just repeats them).
    items, total = await ctx.api.systems.list_waypoints_with_total(s.system, s._count(), s.traits, limit=20)
    s._read(items, total)
    return _fetched(s, ctx)


async def fetch_ships(s: FetchShipsState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    items, total = await ctx.api.fleet.get_ships_with_total(s._count(), limit=20)
    s._read(items, total)
    return _fetched(s, ctx)


async def fetch_market(s: FetchMarketState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.systems.get_market(s.system, s.waypoint)
    return _fetched(s, ctx)


async def fetch_shipyard(s: FetchShipyardState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.systems.get_shipyard(s.system, s.waypoint)
    return _fetched(s, ctx)


async def fetch_agent(s: FetchAgentState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.agent.get_my_agent()
    return _fetched(s, ctx)


async def fetch_contract(s: FetchContractState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.contracts.get_contract(s.contract_id)
    return _fetched(s, ctx)


async def fetch_contracts(s: FetchContractsState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.contracts.get_contract_list()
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


class FetchShipyard(Actor[FetchShipyardState]):
    State = FetchShipyardState
    steps = {FetchPhase.FETCH: fetch_shipyard}


class FetchAgent(Actor[FetchAgentState]):
    State = FetchAgentState
    steps = {FetchPhase.FETCH: fetch_agent}


class FetchContract(Actor[FetchContractState]):
    State = FetchContractState
    steps = {FetchPhase.FETCH: fetch_contract}


class FetchContracts(Actor[FetchContractsState]):
    State = FetchContractsState
    steps = {FetchPhase.FETCH: fetch_contracts}
