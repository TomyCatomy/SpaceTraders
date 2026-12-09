"""Each round's plan next to its outcome, to measure how well the planner estimates (kept on the state)."""
from datetime import datetime

from pydantic import BaseModel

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
