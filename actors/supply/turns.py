"""Limited buyers take turns at a market: one reads the price and buys while the others wait.

Buyers with a price limit (`stop_above`, `max_unit_price`) decide on the price they read just before each lot. Two
ships at one market reading at the same moment both see the price before either bought, so the second one's lots
go past its limit. So each takes the market's `trade_lease` first and keeps it until it is done there; the others
poll every TURN_POLL. Taking it is safe without a lock: the check and the lease (at this step's commit) happen with
no await in between.
"""
from datetime import timedelta

from actors.supply.buy_state import BuyGoodState, BuyPhase, trade_lease
from runtime.actor import Outcome, StepContext

TURN_POLL = timedelta(seconds=3)


async def buy_take_turn(s: BuyGoodState, ctx: StepContext) -> Outcome:
    leases = getattr(ctx.supervisor, "leases", None)
    if leases is not None and leases.holders(trade_lease(s.at, s.good)):
        s.busy_until = ctx.clock.now() + TURN_POLL
        return BuyPhase.TURN
    s.trading = True  # leased with this step's commit, before the market is read
    if s.price is None:
        return BuyPhase.MARKET
    return BuyPhase.CREDITS if s.credits is None else BuyPhase.BUY
