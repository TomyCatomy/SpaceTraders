"""BuyShips' steps: one API call or sub-actor each."""
from actors.buy_ships.plan import _skip, count_types, pick_presence, remaining
from actors.buy_ships.rounds import _after_purchase, _learn_cached, _learn_offers, _next
from actors.buy_ships.signatures import ship_signature
from actors.buy_ships.state import Bought, BuyPhase, BuyShipsError, BuyShipsState, Spot
from actors.fetch import FetchAgentState, FetchShipsState, FetchShipyardState, FetchWaypointsState
from actors.travel import STATIC_MAX_AGE, TravelState
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response, note_ship


async def fetch_ships(s: BuyShipsState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=BuyPhase.SAW_SHIPS)


async def saw_ships(s: BuyShipsState, ctx: StepContext) -> Outcome:
    ships = finished_sub(s, FetchShipsState).result
    if s.before is None:
        s.before = sorted(ship.symbol for ship in ships)
    s.fleet = {ship.symbol: Spot.of(ship) for ship in ships}
    s.price = s.credits = None
    # A ship that is new, ordered, and not in `bought`: a purchase whose response was lost.
    seen = {b.symbol for b in s.bought}
    before = set(s.before)
    for symbol, spot in sorted(s.fleet.items()):
        if symbol in before or symbol in seen:
            continue
        types = count_types({symbol: spot.signature}, s.signatures, s.known_types)
        ship_type = next(iter(types), None)
        if ship_type in s.order:
            price = s.quotes.get(ship_type)
            s.bought.append(Bought(symbol=symbol, ship_type=ship_type, shipyard=spot.waypoint, price=price,
                                   estimated=True))
            s.spent += price or 0
    if s.ship is not None:
        spot = s.fleet.get(s.ship)
        if spot is None:
            raise BuyShipsError(f"{s.ship} is not one of our ships")
        s.location = spot.waypoint
        if s.system is None:
            s.system = spot.system
        if spot.system != s.system:
            raise BuyShipsError(f"{s.ship} is in {spot.system}, not in {s.system}")
    if s.system is None:
        return Call(FetchAgentState(max_age=STATIC_MAX_AGE), then=BuyPhase.SAW_HQ)
    return _next(s)


async def saw_hq(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.system = finished_sub(s, FetchAgentState).result.headquarters.rsplit("-", 1)[0]
    return _next(s)


async def fetch_shipyards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    order = FetchWaypointsState(system=s.system, traits="SHIPYARD", max_age=STATIC_MAX_AGE)
    return Call(order, then=BuyPhase.SAW_SHIPYARDS)


async def saw_shipyards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.shipyards = sorted(w.symbol for w in waypoints)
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
    s.ship, s.location = ship, s.fleet[ship].waypoint
    return _next(s)  # the Call of TravelTo leases the ship before it makes any request


async def arrived(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.location = finished_sub(s, TravelState).dest
    return _next(s)


async def fetch_yard(s: BuyShipsState, ctx: StepContext) -> Outcome:
    # Fresh: prices and specs, now that the presence ship is there.
    return Call(FetchShipyardState(system=s.system, waypoint=s.location), then=BuyPhase.SAW_YARD)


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
    return _next(s)


async def buy(s: BuyShipsState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.purchase_ship(s.target_type, s.location)
    note_ship(ctx, result.ship)  # the new ship, whole
    note_response(ctx, None, result)  # the agent's credits
    ship, transaction = result.ship, result.transaction
    s.known_types[ship.symbol] = transaction.shipType
    s.signatures.setdefault(transaction.shipType, ship_signature(ship))
    s.fleet[ship.symbol] = Spot.of(ship)
    s.bought.append(Bought(symbol=ship.symbol, ship_type=transaction.shipType, shipyard=s.location,
                           price=transaction.price))
    s.spent += transaction.price
    s.credits = result.agent.credits
    s.price = None  # it rose: read the shipyard again before the next purchase
    _after_purchase(ctx)
    return _next(s)
