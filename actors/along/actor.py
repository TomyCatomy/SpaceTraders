"""The RouteStop actor."""
import httpx

from actors.along.state import RouteStopState, StopPhase
from actors.along.steps import (
    buy,
    dock,
    fetch_credits,
    fetch_market,
    next_trade,
    orbit,
    plan,
    saw_credits,
    saw_market,
    sell,
    took,
)
from actors.travel.lots import clamp_lots, lot_units
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, StepContext
from runtime.writeback import note_ship

_MUTATING = (StopPhase.DOCK, StopPhase.SELL, StopPhase.BUY, StopPhase.ORBIT)


class RouteStop(Actor[RouteStopState]):
    State = RouteStopState
    steps = {
        StopPhase.PLAN: plan,
        StopPhase.DOCK: dock,
        StopPhase.MARKET: fetch_market,
        StopPhase.SAW_MARKET: saw_market,
        StopPhase.NEXT: next_trade,
        StopPhase.SELL: sell,
        StopPhase.CREDITS: fetch_credits,
        StopPhase.SAW_CREDITS: saw_credits,
        StopPhase.BUY: buy,
        StopPhase.ORBIT: orbit,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        """A refused request ends the stop at once: the trip must not wait for a trade."""
        refused = isinstance(error, httpx.HTTPStatusError) and 400 <= error.response.status_code < 500
        return refused and error.response.status_code != 429 or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: RouteStopState, ctx: StepContext) -> None:
        """A dock, sale or purchase may have been applied unseen: take the ship as it is."""
        if s.sub is not None or s.phase not in _MUTATING:
            return
        ship = await ctx.api.fleet.get_ship(s.ship)
        note_ship(ctx, ship)
        s.nav_status = ship.nav.status
        held = {item.symbol: item.units for item in ship.cargo.inventory}
        if s.phase is StopPhase.BUY and s.buying is not None:
            before = lot_units([x for x in s.lots if x.good == s.buying.good])
            if held.get(s.buying.good, 0) > before:
                took(s, held[s.buying.good] - before)
        s.lots = clamp_lots(s.lots, held)
        if s.phase is StopPhase.ORBIT:
            s.phase = StopPhase.ORBIT if s.nav_status == "DOCKED" else StopPhase.PLAN
        else:
            s.phase = StopPhase.PLAN
