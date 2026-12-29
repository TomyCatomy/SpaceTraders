"""BuyGood: buy a good at a market, the simplest acquisition."""
from actors.fetch import FetchMarketState, FetchShipState, known_ship
from actors.supply.acquire import SupplyError, acquired_enough, free_room, see_cargo, see_ship
from actors.supply.buy_state import BuyGoodState, BuyPhase
from actors.supply.credits import (
    affordable_units,
    buy_fetch_credits,
    buy_saw_credits,
    delivers_short,
    paid,
    register_claim,
    release_claim,
    wait_for_credits,
)
from actors.supply.turns import buy_take_turn
from actors.travel import TravelState
from client.errors import INSUFFICIENT_CREDITS, error_code, is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response


def _buy_next(s: BuyGoodState, ctx: StepContext) -> Outcome:
    if acquired_enough(s):
        release_claim(s, ctx)  # the budget holds nothing for a buyer that has what it came for
        if s.gained == 0 and s.units > 0:
            raise SupplyError(f"{s.ship}'s hold is full ({s.cargo}); no room for {s.good}")
        return None
    if s.location != s.at or s.nav_status != "DOCKED":
        s.trading = False
        return Call(TravelState(ship=s.ship, dest=s.at, dock=True, allow_burn=s.burn,
                                time_value=s.time_value), then=BuyPhase.ARRIVED)
    if s.limited() and not s.trading:
        return BuyPhase.TURN  # buyers with a price limit take turns at a market (actors/supply/turns.py)
    if s.price is None:
        return BuyPhase.MARKET
    return BuyPhase.CREDITS if s.credits is None else BuyPhase.BUY


async def buy_fetch_ship(s: BuyGoodState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise SupplyError(f"no ship to buy {s.good} with")
    return Call(known_ship(s.ship, s.fresh_ship), then=BuyPhase.SAW_SHIP)


async def buy_saw_ship(s: BuyGoodState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipState)
    see_ship(s, fetched.result)
    if fetched.from_cache and free_room(s) <= 0:  # "no room" ends the buy: never on the cache's word alone
        s.fresh_ship = True
        return BuyPhase.SHIP
    s.fresh_ship = False
    s.price = s.trade_volume = s.credits = None
    if s.start_held is None:
        s.start_held = s.held
    register_claim(s, ctx)
    return _buy_next(s, ctx)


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
            release_claim(s, ctx)
            return None  # the price climbed past the limit while buying: done with what it has
        raise SupplyError(f"{s.good} costs {trade.purchasePrice} at {s.at}, above the limit {s.max_unit_price}")
    if s.stop_above is not None and trade.purchasePrice > s.stop_above:
        release_claim(s, ctx)
        return None  # too dear now: done with what it has
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _buy_next(s, ctx)


async def buy_purchase(s: BuyGoodState, ctx: StepContext) -> Outcome:
    if s.credits is None:
        return BuyPhase.CREDITS
    lot = min(s.trade_volume, s.start_held + s.units - s.held, free_room(s))
    affordable = affordable_units(s, lot, ctx)
    if affordable < 1:
        if delivers_short(s):
            release_claim(s, ctx)
            return None
        return wait_for_credits(s, ctx)
    s.waiting_credits = False
    units = min(lot, affordable)
    result = await ctx.api.fleet.purchase(s.ship, s.good, units)
    note_response(ctx, s.ship, result)
    see_cargo(s, result.cargo)
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    s.credits = result.agent.credits
    paid(s, ctx, result.transaction.totalPrice)
    if s.limited():
        s.price = None  # the purchase moved the price: read it again before the next lot
    return _buy_next(s, ctx)


class BuyGood(Actor[BuyGoodState]):
    State = BuyGoodState
    steps = {
        BuyPhase.SHIP: buy_fetch_ship,
        BuyPhase.SAW_SHIP: buy_saw_ship,
        BuyPhase.ARRIVED: buy_arrived,
        BuyPhase.TURN: buy_take_turn,
        BuyPhase.MARKET: buy_fetch_market,
        BuyPhase.SAW_MARKET: buy_saw_market,
        BuyPhase.CREDITS: buy_fetch_credits,
        BuyPhase.SAW_CREDITS: buy_saw_credits,
        BuyPhase.BUY: buy_purchase,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        """Too few credits (4600) is never permanent: it waits and re-checks (reconcile)."""
        if error_code(error) == INSUFFICIENT_CREDITS:
            return False
        return isinstance(error, SupplyError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: BuyGoodState, ctx: StepContext) -> None:
        """A purchase may have been applied unseen: re-read the ship (`start_held` stays, so nothing is bought
        twice), and read the credits from the API too (a refused purchase means they moved). After any failed step
        the ship is read from the server."""
        if s.sub is None:
            s.fresh_ship = True
        if s.sub is None and s.phase is BuyPhase.BUY:
            s.phase = BuyPhase.SHIP
            s.credits, s.recheck = None, True
