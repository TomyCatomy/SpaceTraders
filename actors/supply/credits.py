"""BuyGood and credits: every lot is sized to what the agent can afford, and a buyer short of credits waits.

A contract's goods are paid for from the same credits the rest of the fleet spends, so credits may run out while an
accepted contract still needs goods. Failing then would give the contract up for want of a moment's cash, so the
buyer waits CREDITS_WAIT, re-reads the market and the credits, and carries on once one unit is affordable. The
credits come from the last purchase response (write-back) or a short-lived read (`CREDITS_MAX_AGE`); after a refused
purchase (4600) or a crash they are read fresh from the API. The waiting buyer is `parked()`, not stalled.
"""
from datetime import timedelta

from actors.fetch import FetchAgentState
from actors.supply.buy_state import BuyGoodState, BuyPhase
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub

INSUFFICIENT_CREDITS = 4600  # MarketTradeInsufficientCreditsError
CREDITS_WAIT = timedelta(seconds=60)  # between checks while the agent cannot afford one unit
CREDITS_MAX_AGE = timedelta(seconds=10)  # how old cached credits may be for the check, unless `recheck`


async def buy_fetch_credits(s: BuyGoodState, ctx: StepContext) -> Outcome:
    max_age = None if s.recheck else CREDITS_MAX_AGE
    return Call(FetchAgentState(max_age=max_age), then=BuyPhase.SAW_CREDITS)


async def buy_saw_credits(s: BuyGoodState, ctx: StepContext) -> Outcome:
    s.credits, s.recheck = finished_sub(s, FetchAgentState).result.credits, False
    return BuyPhase.BUY


def wait_for_credits(s: BuyGoodState, ctx: StepContext) -> Outcome:
    """Cannot afford one unit at the price seen: give the market's turn back, wait, and look again."""
    s.waiting_credits, s.price_seen = True, s.price
    s.trading, s.price, s.credits = False, None, None
    s.busy_until = ctx.clock.now() + CREDITS_WAIT
    return BuyPhase.TURN if s.limited() else BuyPhase.MARKET
