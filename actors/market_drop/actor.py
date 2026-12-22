"""The SellAtMarket actor and its steps."""
from actors.fetch import FetchMarketState, FetchShipState
from actors.market_drop.state import (
    MarketDropError,
    MarketDropPhase,
    SaleLot,
    SellAtMarketState,
    next_phase,
    see_cargo,
    see_ship,
)
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub
from runtime.writeback import note_response


async def fetch_ship(s: SellAtMarketState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=MarketDropPhase.SAW_SHIP)


async def saw_ship(s: SellAtMarketState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    return next_phase(s)


async def arrived(s: SellAtMarketState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    s.trade_volume = None
    return MarketDropPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def fetch_market(s: SellAtMarketState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=system_of(s.market), waypoint=s.market), then=MarketDropPhase.SAW_MARKET)


async def saw_market(s: SellAtMarketState, ctx: StepContext) -> Outcome:
    market = finished_sub(s, FetchMarketState).result
    volumes = {g.symbol: g.tradeVolume for g in market.tradeGoods or []}
    if s.good not in volumes:
        raise MarketDropError(f"{s.market} does not trade {s.good}")
    s.trade_volume, s.unseen_sale = volumes[s.good], False
    return next_phase(s)


async def sell(s: SellAtMarketState, ctx: StepContext) -> Outcome:
    units = min(s.to_sell(), s.trade_volume)
    result = await ctx.api.fleet.sell(s.ship, s.good, units)
    note_response(ctx, s.ship, result)
    sold = result.transaction
    see_cargo(s, result.cargo)
    s.unseen_sale = False  # this answer carries the price after any earlier sale
    s.lots = [*s.lots, SaleLot(at=sold.timestamp, units=sold.units, unit_price=sold.pricePerUnit)]
    s.earned += sold.totalPrice
    return next_phase(s)


class SellAtMarket(Actor[SellAtMarketState]):
    State = SellAtMarketState
    steps = {
        MarketDropPhase.SHIP: fetch_ship,
        MarketDropPhase.SAW_SHIP: saw_ship,
        MarketDropPhase.ARRIVED: arrived,
        MarketDropPhase.MARKET: fetch_market,
        MarketDropPhase.SAW_MARKET: saw_market,
        MarketDropPhase.SELL: sell,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, MarketDropError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: SellAtMarketState, ctx: StepContext) -> None:
        """A sale may have been applied unseen: read the ship again (`floor` stays, so the cap holds). Its price
        never reached the cache either, so the market is read again if no later sale answers."""
        if s.sub is None and s.phase is MarketDropPhase.SELL:
            s.phase, s.unseen_sale = MarketDropPhase.SHIP, True
