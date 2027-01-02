"""The trade log (runtime/trades/): each buy lot of a trade actor or route stop with its sales."""
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from hq.deps import Cache, RunningActors, Services
from hq.errors import HQError
from hq.trade_reads import cached_holds, trade_rows
from runtime.trades import STAGES, Trade, TradeTotals, totals, trade_log
from runtime.trades.model import system_of

router = APIRouter(tags=["cache"])


class Trades(BaseModel):
    totals: TradeTotals  # completed trades only, over every match (whatever `stage` and `limit`)
    stages: dict[str, int]  # matches per stage
    rows: list[Trade]  # planned first, then newest first
    cut: bool  # more rows matched than `limit`


@router.get("/trades", response_model=Trades)
def get_trades(hq: Services, cache: Cache, actors: RunningActors,
               stage: Annotated[str | None, Query(description=f"one of {', '.join(STAGES)}")] = None,
               since: Annotated[datetime | None, Query(description="last movement from this time on")] = None,
               hours: Annotated[float | None, Query(gt=0, description="last movement in the last this many")] = None,
               system: Annotated[str | None, Query(description="bought or sold in this system")] = None,
               operation_id: str | None = None, ship: str | None = None, good: str | None = None,
               limit: Annotated[int, Query(ge=0, le=5000)] = 200) -> Trades:
    """Trades with stage, buy cost, sale revenue and net (refuels and jumps apart). Trading performance means
    `totals`: completed trades only. `since` / `hours` select by the last movement (completed: the last sale)."""
    if stage is not None and stage not in STAGES:
        raise HQError(422, f"unknown stage {stage}; use {list(STAGES)}", "bad_params")
    since = since or (None if hours is None else hq.clock.now() - timedelta(hours=hours))
    if since is not None and since.tzinfo is None:
        raise HQError(422, "since needs a time zone (e.g. a trailing Z)", "bad_params")
    found = [t for t in trade_log(trade_rows(cache), cached_holds(cache), actors)
             if _matches(t, since, system, operation_id, ship, good)]
    rows = [t for t in found if stage is None or t.stage == stage]
    stages = {name: count for name in STAGES if (count := sum(t.stage == name for t in found))}
    return Trades(totals=totals(found), stages=stages, rows=rows[:limit], cut=len(rows) > limit)


def _matches(t: Trade, since: datetime | None, system: str | None, operation_id: str | None, ship: str | None,
             good: str | None) -> bool:
    last = t.closed_at or t.first_sold_at or t.bought_at  # None: planned, which is current
    places = {system_of(w) for w in (t.buy_waypoint, t.sell_waypoint) if w}
    return ((since is None or last is None or last >= since) and (system is None or system in places)
            and operation_id in (None, t.operation_id) and ship in (None, t.ship) and good in (None, t.good))
