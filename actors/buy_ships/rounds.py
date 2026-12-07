"""What the steps learn and which phase comes next."""
from actors.buy_ships.plan import _choose_yard, _skip, remaining
from actors.buy_ships.signatures import offer_signature
from actors.buy_ships.state import BuyPhase, BuyShipsState
from actors.travel import TravelState
from models.systems.shipyard import ShipyardShip
from runtime.actor import Call, Outcome, StepContext
from runtime.cache import SHIPS_LIST_KEY


def _next(s: BuyShipsState) -> Outcome:
    """What to do next, from the fleet as last seen and this visit's reads."""
    while True:
        rest = remaining(s)
        if not rest:
            return None
        if s.shipyards is None:
            return BuyPhase.SHIPYARDS
        if not s.yards_read:
            return BuyPhase.YARDS
        ship_type = next(iter(rest))
        yard = _choose_yard(s, ship_type)
        if yard is None:
            _skip(s, ship_type, f"not sold in {s.system}")
            continue
        if s.ship is None:
            return BuyPhase.PICK
        if s.location != yard:
            s.price = s.credits = None
            return Call(TravelState(ship=s.ship, dest=yard, dock=s.dock), then=BuyPhase.ARRIVED)
        if s.price is None or s.target_type != ship_type:
            s.target_type, s.price = ship_type, None
            return BuyPhase.YARD
        if s.credits is None:
            return BuyPhase.CREDITS
        if s.credits - s.price < s.credit_reserve:
            _skip(s, ship_type, f"costs {s.price}; the agent has {s.credits}, the reserve is {s.credit_reserve}")
            continue
        if s.max_total_price is not None and s.spent + s.price > s.max_total_price:
            _skip(s, ship_type, f"costs {s.price}; {s.spent} spent of max_total_price {s.max_total_price}")
            continue
        return BuyPhase.BUY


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
        for price in reader.ship_prices(ship_type, system=s.system, since=since):
            if ship_type in s.sells.get(price.shipyard, []):
                s.prices_seen.setdefault(price.shipyard, {}).setdefault(ship_type, price.purchase_price)


def _after_purchase(ctx: StepContext) -> None:
    """The fleet changed: drop the cache's ship list and wake a running dispatcher to list it again."""
    invalidate = getattr(ctx.cache, "invalidate_list", None)
    if invalidate is not None:
        invalidate(SHIPS_LIST_KEY)
    supervisor = ctx.supervisor
    if supervisor is not None:
        for state in supervisor.snapshot():
            if state.get("kind") == "dispatcher":
                supervisor.nudge(state["actor_id"])
