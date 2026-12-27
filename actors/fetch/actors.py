"""The fetch actors, one per state."""
from actors.fetch.states import (
    FetchAgentState,
    FetchConstructionState,
    FetchContractsState,
    FetchContractState,
    FetchJumpGateState,
    FetchMarketState,
    FetchPhase,
    FetchShipsState,
    FetchShipState,
    FetchShipyardState,
    FetchSupplyChainState,
    FetchWaypointsState,
    FetchWaypointState,
)
from actors.fetch.steps import (
    fetch_agent,
    fetch_construction,
    fetch_contract,
    fetch_contracts,
    fetch_jump_gate,
    fetch_market,
    fetch_ship,
    fetch_ships,
    fetch_shipyard,
    fetch_supply_chain,
    fetch_waypoint,
    fetch_waypoints,
)
from runtime.actor import Actor


class FetchShip(Actor[FetchShipState]):
    State = FetchShipState
    steps = {FetchPhase.FETCH: fetch_ship}


class FetchShips(Actor[FetchShipsState]):
    State = FetchShipsState
    steps = {FetchPhase.FETCH: fetch_ships}


class FetchWaypoints(Actor[FetchWaypointsState]):
    State = FetchWaypointsState
    steps = {FetchPhase.FETCH: fetch_waypoints}


class FetchWaypoint(Actor[FetchWaypointState]):
    State = FetchWaypointState
    steps = {FetchPhase.FETCH: fetch_waypoint}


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


class FetchJumpGate(Actor[FetchJumpGateState]):
    State = FetchJumpGateState
    steps = {FetchPhase.FETCH: fetch_jump_gate}


class FetchConstruction(Actor[FetchConstructionState]):
    State = FetchConstructionState
    steps = {FetchPhase.FETCH: fetch_construction}


class FetchSupplyChain(Actor[FetchSupplyChainState]):
    State = FetchSupplyChainState
    steps = {FetchPhase.FETCH: fetch_supply_chain}
