"""Each round's plan next to its outcome, to measure how well the planner estimates (kept on the state)."""
from datetime import datetime

from pydantic import BaseModel

from runtime.outcomes import close_outcome, note_outcome
from runtime.writeback import operation_of

HISTORY_SIZE = 20  # rounds kept


class RoundRecord(BaseModel):
    good: str
    buy_market: str
    sell_market: str
    planned_units: int
    planned_gross: int  # the plan's revenue - cost (fuel not included: TravelTo buys it outside the round's books)
    planned_seconds: int  # the plan's flight seconds plus ROUND_OVERHEAD_SECONDS
    units: int  # sold this round
    gross: int  # earned - spent this round
    seconds: float  # from choosing the plan to the last sale


class RoundStart(BaseModel):
    at: datetime
    earned: int
    spent: int
    sold: int


def _start_round(s, now: datetime) -> None:
    """Mark where the round's books start (at PLAN; a replan restarts the mark)."""
    s.round_start = RoundStart(at=now, earned=s.earned, spent=s.spent, sold=s.sold)


def _end_round(s, now: datetime) -> None:
    """After the round's last sale: append its record (latest HISTORY_SIZE kept)."""
    plan, start = s.plan, s.round_start
    if plan is None or start is None:
        return
    record = RoundRecord(
        good=plan.good, buy_market=plan.buy_market, sell_market=plan.sell_market, planned_units=plan.units,
        planned_gross=plan.revenue - plan.cost, planned_seconds=plan.seconds, units=s.sold - start.sold,
        gross=(s.earned - start.earned) - (s.spent - start.spent), seconds=(now - start.at).total_seconds())
    s.history = [*s.history, record][-HISTORY_SIZE:]
    s.round_start = None


def _log_round(s, ctx) -> None:
    """The finished round in the opportunity log (runtime/outcomes/): the plan's profit against what the ledger shows
    this ship made for its operation since the plan was chosen. Keyed by the round's start, so a replay is a no-op."""
    plan, start = s.plan, s.round_start
    operation = operation_of(ctx, s.ship)
    if plan is None or start is None or operation is None:
        return
    key, now = f"trade:{s.actor_id}:{start.at.isoformat()}", ctx.clock.now()
    note_outcome(ctx.cache, key, kind="trade", operation_id=operation, at=start.at, ship=s.ship, expected=plan.profit,
                 expected_per_hour=round(plan.profit_per_hour, 1), source="planner",
                 inputs={"good": plan.good, "buy_market": plan.buy_market, "sell_market": plan.sell_market,
                         "units": plan.units, "seconds": plan.seconds, "fuel_cost": plan.fuel_cost,
                         "jumps": len(plan.via), "jump_cost": plan.jump_cost,
                         "modes": list(plan.modes)})
    close_outcome(ctx.cache, key, now)
