"""The fetch steps: served from the cache when fresh enough, else one GET."""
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
)
from runtime.actor import Outcome, StepContext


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


async def fetch_jump_gate(s: FetchJumpGateState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.systems.get_jump_gate(s.system, s.waypoint)
    return _fetched(s, ctx)


async def fetch_construction(s: FetchConstructionState, ctx: StepContext) -> Outcome:
    s.result = await ctx.api.systems.get_construction(s.system, s.waypoint)
    return _fetched(s, ctx)


async def fetch_supply_chain(s: FetchSupplyChainState, ctx: StepContext) -> Outcome:
    if _from_cache(s, ctx):
        return None
    s.result = await ctx.api.systems.get_supply_chain()
    return _fetched(s, ctx)
