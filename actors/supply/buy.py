"""BuyGood: buy a good at a market, the simplest acquisition."""
from enum import StrEnum
from typing import Literal

from actors.fetch import FetchMarketState, FetchShipState
from actors.supply.acquire import AcquireState, SupplyError, acquired_enough, free_room, see_cargo, see_ship
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response


class BuyPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    BUY = "BUY"


class BuyGoodState(AcquireState):
    """
    Buy `units` of `good` at the market at `at`: read the ship (fresh), travel there (docked), read the market
    (fresh: prices are only shown while a ship is there), buy in transactions of at most `tradeVolume`. Ends docked
    at the market. With a price limit it reads the market before every lot (a purchase moves the price): above
    `max_unit_price` it ends DONE with what it has, or fails (SupplyError) if it has bought nothing; above
    `stop_above` it ends DONE (maybe with nothing bought). Also fails when the good is not for sale there, or the hold
    is full of other goods before anything was bought.
    """
    kind: Literal["acquire_buy"] = "acquire_buy"
    phase: BuyPhase = BuyPhase.SHIP

    max_unit_price: int | None = None
    # Re-read the market before every lot, and once the price is above this, stop (DONE) with what it has. For goods
    # whose price climbs as we buy (scarce goods, small trade volumes).
    stop_above: int | None = None
    # This visit to the market: cleared on every read of the ship.
    price: int | None = None
    trade_volume: int | None = None

    bought: int = 0  # bookkeeping (lost for a purchase whose response a crash lost)
    spent: int = 0


def _buy_next(s: BuyGoodState) -> Outcome:
    if acquired_enough(s):
        if s.gained == 0 and s.units > 0:
            raise SupplyError(f"{s.ship}'s hold is full ({s.cargo}); no room for {s.good}")
        return None
    if s.location != s.at or s.nav_status != "DOCKED":
        return Call(TravelState(ship=s.ship, dest=s.at, dock=True, allow_burn=s.burn,
                                time_value=s.time_value), then=BuyPhase.ARRIVED)
    return BuyPhase.MARKET if s.price is None else BuyPhase.BUY


async def buy_fetch_ship(s: BuyGoodState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise SupplyError(f"no ship to buy {s.good} with")
    return Call(FetchShipState(ship=s.ship), then=BuyPhase.SAW_SHIP)


async def buy_saw_ship(s: BuyGoodState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    s.price = s.trade_volume = None
    if s.start_held is None:
        s.start_held = s.held
    return _buy_next(s)


async def buy_arrived(s: BuyGoodState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return BuyPhase.SHIP  # the trip may have left FUEL in the hold: count the room from a fresh read


async def buy_fetch_market(s: BuyGoodState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=s.system, waypoint=s.at), then=BuyPhase.SAW_MARKET)


async def buy_saw_market(s: BuyGoodState, ctx: StepContext) -> Outcome:
    market = finished_sub(s, FetchMarketState).result
    trade = next((g for g in market.tradeGoods or [] if g.symbol == s.good and g.type != "IMPORT"), None)
    if trade is None:
        raise SupplyError(f"{s.good} is not for sale at {s.at}")
    if s.max_unit_price is not None and trade.purchasePrice > s.max_unit_price:
        if s.gained > 0:
            return None  # the price climbed past the limit while buying: done with what it has
        raise SupplyError(f"{s.good} costs {trade.purchasePrice} at {s.at}, above the limit {s.max_unit_price}")
    if s.stop_above is not None and trade.purchasePrice > s.stop_above:
        return None  # too dear now: done with what it has
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _buy_next(s)


async def buy_purchase(s: BuyGoodState, ctx: StepContext) -> Outcome:
    units = min(s.trade_volume, s.start_held + s.units - s.held, free_room(s))
    result = await ctx.api.fleet.purchase(s.ship, s.good, units)
    note_response(ctx, s.ship, result)
    see_cargo(s, result.cargo)
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    if s.stop_above is not None or s.max_unit_price is not None:
        s.price = None  # the purchase moved the price: read it again before the next lot
    return _buy_next(s)


class BuyGood(Actor[BuyGoodState]):
    State = BuyGoodState
    steps = {
        BuyPhase.SHIP: buy_fetch_ship,
        BuyPhase.SAW_SHIP: buy_saw_ship,
        BuyPhase.ARRIVED: buy_arrived,
        BuyPhase.MARKET: buy_fetch_market,
        BuyPhase.SAW_MARKET: buy_saw_market,
        BuyPhase.BUY: buy_purchase,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: BuyGoodState, ctx: StepContext) -> None:
        """A purchase may have been applied unseen: re-read the ship (`start_held` stays, so nothing is bought
        twice)."""
        if s.sub is None and s.phase is BuyPhase.BUY:
            s.phase = BuyPhase.SHIP
