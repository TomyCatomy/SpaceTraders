"""BuyShips' steps: one API call or sub-actor each."""
from datetime import timedelta

from actors.buy_ships.budget import ask_for_price, bought
from actors.buy_ships.choose import _see_cache
from actors.buy_ships.fleet_view import _see_fleet, _see_purchase
from actors.buy_ships.plan import _skip, pick_presence, remaining
from actors.buy_ships.rounds import _learn_cached, _learn_offers, _next, _nudge_dispatchers
from actors.buy_ships.state import BuyPhase, BuyShipsError, BuyShipsState, system_of
from actors.fetch import FetchAgentState, FetchShipsState, FetchShipyardState, FetchWaypointsState
from actors.travel import STATIC_MAX_AGE, TravelState
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_bought, note_response

FLEET_MAX_AGE = timedelta(minutes=10)  # how old a cached fleet list a new order may start from


async def fetch_ships(s: BuyShipsState, ctx: StepContext) -> Outcome:
    # A new order may start from the cached list (purchases join it). A re-listing (after a failed purchase, which
    # may have sold us a ship unseen) asks the server.
    max_age = FLEET_MAX_AGE if s.before is None else None
    return Call(FetchShipsState(max_age=max_age), then=BuyPhase.SAW_SHIPS)


async def saw_ships(s: BuyShipsState, ctx: StepContext) -> Outcome:
    if s.anywhere is None:  # neither a shipyard nor a system given: the cheapest known source, wherever it is
        s.anywhere = s.shipyard is None and s.system is None
        s.allow_jump = s.allow_jump or s.anywhere
    _see_fleet(s, finished_sub(s, FetchShipsState).result)
    _see_cache(s, ctx)
    if s.system is None and s.shipyard is not None:
        s.system = system_of(s.shipyard)
    if s.system is None:
        return Call(FetchAgentState(max_age=STATIC_MAX_AGE), then=BuyPhase.SAW_HQ)
    return _next(s)


async def saw_hq(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.system = system_of(finished_sub(s, FetchAgentState).result.headquarters)
    return _next(s)


async def fetch_shipyards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    order = FetchWaypointsState(system=s.system, traits="SHIPYARD", max_age=STATIC_MAX_AGE)
    return Call(order, then=BuyPhase.SAW_SHIPYARDS)


async def saw_shipyards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.shipyards = sorted(w.symbol for w in waypoints if s.shipyard in (None, w.symbol))
    s.coords.update({w.symbol: (w.x, w.y) for w in waypoints})
    s.coords.update({spot.waypoint: (spot.x, spot.y) for spot in s.fleet.values()})
    s.yard_cursor = 0
    s.yards_read = not s.shipyards
    return _next(s)


async def fetch_yards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    order = FetchShipyardState(system=s.system, waypoint=s.shipyards[s.yard_cursor], max_age=STATIC_MAX_AGE)
    return Call(order, then=BuyPhase.SAW_YARDS)


async def saw_yards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipyardState)
    s.sells[fetched.waypoint] = sorted(t.type for t in fetched.result.shipTypes)
    if fetched.result.ships and ctx.clock.now() - fetched.fetched_at <= s.price_max_age:
        _learn_offers(s, fetched.waypoint, fetched.result.ships)
    s.yard_cursor += 1
    if s.yard_cursor < len(s.shipyards):
        return BuyPhase.YARDS
    s.yards_read = True
    _learn_cached(s, ctx)
    return _next(s)


async def pick(s: BuyShipsState, ctx: StepContext) -> Outcome:
    leased = ctx.supervisor.leases.snapshot() if ctx.supervisor is not None else {}
    ship = pick_presence(s, s.yards[next(iter(remaining(s)))], leased)
    if ship is None:
        raise BuyShipsError(f"no unleased ship in {s.system} to stand at the shipyard")
    s.ship, s.location = ship, s.fleet[ship].here()
    return _next(s)  # the Call of TravelTo leases the ship before it makes any request


async def arrived(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.location = finished_sub(s, TravelState).dest
    return _next(s)


async def fetch_yard(s: BuyShipsState, ctx: StepContext) -> Outcome:
    # Fresh: prices and specs, now that the presence ship is there.
    return Call(FetchShipyardState(system=system_of(s.location), waypoint=s.location), then=BuyPhase.SAW_YARD)


async def saw_yard(s: BuyShipsState, ctx: StepContext) -> Outcome:
    shipyard = finished_sub(s, FetchShipyardState).result
    if shipyard.ships is None:
        raise BuyShipsError(f"{s.location} shows no prices: {s.ship} is not there")
    _learn_offers(s, s.location, shipyard.ships)
    offer = next((o for o in shipyard.ships if o.type == s.target_type), None)
    if offer is None:
        _skip(s, s.target_type, f"not for sale at {s.location}")
    else:
        s.price = offer.purchasePrice
    return _next(s)


async def fetch_credits(s: BuyShipsState, ctx: StepContext) -> Outcome:
    return Call(FetchAgentState(), then=BuyPhase.SAW_CREDITS)


async def saw_credits(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.credits = finished_sub(s, FetchAgentState).result.credits
    ask_for_price(s, ctx)
    return _next(s)


async def buy(s: BuyShipsState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.purchase_ship(s.target_type, s.location)
    note_bought(ctx, result.ship)  # the new ship, whole: it joins the cached fleet list
    note_response(ctx, None, result)  # the agent's credits
    _see_purchase(s, result)
    bought(s, ctx, result.transaction.price)
    _nudge_dispatchers(ctx)  # to put it to work
    return _next(s)


async def hand(s: BuyShipsState, ctx: StepContext) -> Outcome:
    """Everything bought: wait (for a nudge) until the dispatcher has handed over every ship bought for someone."""
    if s.handing():
        s.awaiting_nudge = True
        return BuyPhase.HAND
    return _next(s)
