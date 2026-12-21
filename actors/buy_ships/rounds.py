"""What the steps learn and which phase comes next."""
from actors.buy_ships.plan import _choose_yard, _skip, remaining
from actors.buy_ships.signatures import offer_signature
from actors.buy_ships.state import BuyPhase, BuyShipsState, system_of
from actors.jump import jump_path
from actors.travel import TravelState
from models.systems.shipyard import ShipyardShip
from runtime.actor import Call, Outcome, StepContext
from runtime.cache import SHIPS_LIST_KEY

_SKIPPED = object()  # `_next_for` skipped the type: look at the next one


def _next(s: BuyShipsState) -> Outcome:
    """What to do next, from the fleet as last seen and this visit's reads."""
    while rest := remaining(s):
        ship_type = next(iter(rest))
        if ship_type not in s.yards and (s.shipyards is None or not s.yards_read):  # a chosen source needs no reads
            return BuyPhase.SHIPYARDS if s.shipyards is None else BuyPhase.YARDS
        outcome = _next_for(s, ship_type)
        if outcome is not _SKIPPED:
            return outcome
    return BuyPhase.HAND if s.handing() else None


def _next_for(s: BuyShipsState, ship_type: str) -> Outcome | object:
    yard = _choose_yard(s, ship_type)
    if yard is None:
        return _skipped(s, ship_type, f"not sold {f'at {s.shipyard}' if s.shipyard else f'in {s.system}'}")
    if s.location != yard and _stationed(s, yard):  # another ship of ours is docked there: buy without moving
        s.location, s.price, s.credits = yard, None, None
    if s.location == yard:
        return _at_yard(s, yard, ship_type)
    return BuyPhase.PICK if s.ship is None else _at_yard(s, yard, ship_type)


def _stationed(s: BuyShipsState, yard: str) -> bool:
    """Whether a ship of ours (as last listed, e.g. a probe kept there by a `stay` actor) is docked at `yard`."""
    return any(spot.waypoint == yard and spot.docked for symbol, spot in s.fleet.items() if symbol != s.ship)


def _at_yard(s: BuyShipsState, yard: str, ship_type: str) -> Outcome | object:
    """Go to `yard`, read its price of `ship_type` and the credits, then buy, unless the price is out of reach."""
    if s.location != yard:
        s.price = s.credits = None
        trip = TravelState(ship=s.ship, dest=yard, dock=s.dock, allow_jump=s.allow_jump, via=_via(s, yard))
        return Call(trip, then=BuyPhase.ARRIVED)
    if s.price is None or s.target_type != ship_type:
        s.target_type, s.price = ship_type, None
        return BuyPhase.YARD
    if s.credits is None:
        return BuyPhase.CREDITS
    why = _unaffordable(s)
    return BuyPhase.BUY if why is None else _skipped(s, ship_type, why)


def _via(s: BuyShipsState, yard: str) -> list[str]:
    """The gates of the presence ship's trip when it takes several jumps (one jump: the Journey finds its gate)."""
    start = system_of(s.location) if s.location else s.fleet[s.ship].system if s.ship in s.fleet else None
    path = None if start is None else jump_path(s.links, start, system_of(yard), s.max_jumps)
    return [link.dest for link in path] if path and len(path) > 1 else []


def _unaffordable(s: BuyShipsState) -> str | None:
    if s.budgeted and s.budget_note is not None:
        return f"costs {s.price}; the budget holds it back: {s.budget_note}"
    if not s.budgeted and s.credits - s.price < s.credit_reserve:
        return f"costs {s.price}; the agent has {s.credits}, the reserve is {s.credit_reserve}"
    if s.max_unit_price is not None and s.price > s.max_unit_price:
        return f"costs {s.price}, above max_unit_price {s.max_unit_price}"
    if s.max_total_price is not None and s.spent + s.price > s.max_total_price:
        return f"costs {s.price}; {s.spent} spent of max_total_price {s.max_total_price}"
    return None


def _skipped(s: BuyShipsState, ship_type: str, reason: str) -> object:
    _skip(s, ship_type, reason)
    return _SKIPPED


def _learn_offers(s: BuyShipsState, yard: str, offers: list[ShipyardShip]) -> None:
    for offer in offers:
        s.signatures[offer.type] = offer_signature(offer)
        s.prices_seen.setdefault(yard, {})[offer.type] = offer.purchasePrice
        s.quotes[offer.type] = offer.purchasePrice


def _learn_cached(s: BuyShipsState, ctx: StepContext) -> None:
    """Known prices and specs from the cache (filled by any ship that read a shipyard), if there is one."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "ship_prices"):
        return
    for ship_type, offer in reader.ship_specs(s.system).items():
        s.signatures.setdefault(ship_type, offer_signature(offer))
    since = ctx.clock.now() - s.price_max_age
    for ship_type in s.order:
        _learn_cached_prices(s, ship_type, reader.ship_prices(ship_type, system=s.system, since=since))


def _learn_cached_prices(s: BuyShipsState, ship_type: str, prices: list) -> None:
    for price in prices:
        if ship_type in s.sells.get(price.shipyard, []):
            s.prices_seen.setdefault(price.shipyard, {}).setdefault(ship_type, price.purchase_price)


def _after_purchase(ctx: StepContext) -> None:
    """The fleet changed: drop the cache's ship list and wake a running dispatcher to list it again."""
    invalidate = getattr(ctx.cache, "invalidate_list", None)
    if invalidate is not None:
        invalidate(SHIPS_LIST_KEY)
    if ctx.supervisor is not None:
        _nudge_dispatchers(ctx.supervisor)


def _nudge_dispatchers(supervisor) -> None:
    for state in supervisor.snapshot():
        if state.get("kind") == "dispatcher":
            supervisor.nudge(state["actor_id"])
