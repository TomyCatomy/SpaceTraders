"""
Fetch actors: read one thing from the game (a ship, a system's waypoints or one of them, a market, a shipyard, a
jump gate, a construction site, the supply chain, our agent, our contracts) as a sub-actor.

    return Call(FetchShipState(ship=s.ship), then=Phase.SAW_SHIP)
    ...
    ship = finished_sub(s, FetchShipState).result   # models.fleet.ship.Ship

Callers say how stale an answer they accept with `max_age`: None (the default) asks for the server's current answer;
a timedelta accepts a cached answer fetched at most that long ago. Use None for anything that changes under us
(ship position, fuel, cargo, credits) and a long age for what rarely changes (waypoint coordinates and traits).
Our own ships are the exception: every action writes its response back, so a step about to act takes `known_ship`
(the cached ship, the server after a failure).

The cache hook is `StepContext.cache` (protocol and contract: runtime/fetch_cache.py). With no cache set, every
fetch makes exactly one API call. With a cache set on the context (`SqlFetchCache`, runtime/cache.py) every fetch
actor consults and fills it in `_from_cache()` / `_fetched()` below, before and after its API call; callers do not
change. The result lives in the caller's persisted state (in `sub`) only until the caller's `then` step consumes it.

Fetch actors only read, so they claim nothing and need no reconcile: after a crash the fetch simply runs again.
"""
from actors.fetch.actors import (
    FetchAgent,
    FetchConstruction,
    FetchContract,
    FetchContracts,
    FetchJumpGate,
    FetchMarket,
    FetchShip,
    FetchShips,
    FetchShipyard,
    FetchSupplyChain,
    FetchWaypoint,
    FetchWaypoints,
)
from actors.fetch.known import SHIP_MAX_AGE, known_ship
from actors.fetch.states import (
    FetchAgentState,
    FetchConstructionState,
    FetchContractsState,
    FetchContractState,
    FetchJumpGateState,
    FetchMarketState,
    FetchShipsState,
    FetchShipState,
    FetchShipyardState,
    FetchState,
    FetchSupplyChainState,
    FetchWaypointsState,
    FetchWaypointState,
)

__all__ = [
    "FetchAgent", "FetchAgentState", "FetchConstruction", "FetchConstructionState", "FetchContract",
    "FetchContracts", "FetchContractsState", "FetchContractState", "FetchJumpGate", "FetchJumpGateState",
    "FetchMarket", "FetchMarketState", "FetchShip", "FetchShips", "FetchShipsState", "FetchShipState",
    "FetchShipyard", "FetchShipyardState", "FetchState", "FetchSupplyChain", "FetchSupplyChainState",
    "FetchWaypoint", "FetchWaypoints", "FetchWaypointsState",
    "FetchWaypointState", "known_ship", "SHIP_MAX_AGE",
]
