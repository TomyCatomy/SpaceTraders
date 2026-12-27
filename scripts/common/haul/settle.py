"""A finished order: what the ledger says it made, taken into its haul."""
from datetime import datetime, timedelta

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.record import SKIP, Haul, Running, State
from scripts.common.haul.trip import Actual


async def settle(hq: HaulHq, state: State, ship: str, failed: str | None, now: datetime,
                 cfg: HaulConfig) -> tuple[Running, bool]:
    """Take the finished order of `ship` into its haul; `failed`: why the actor did not end well. Returns the order and
    whether it went wrong (failed, or traded nothing where it was to trade).
    After a sale the haul stays open: `sale.py` ends it once its goods are gone."""
    leg = state.legs.pop(ship)
    rows = await hq.ledger(operation_id=leg.actor_id)
    money = sum(e.amount for e in rows)
    kind = "PURCHASE" if leg.side == "buy" else "SELL"
    trades = [e for e in rows if e.kind == kind and e.good not in SKIP]
    haul = state.open.pop(ship, None) or Haul(ship=ship, buy=leg.buy, sell=leg.sell, goods=leg.goods,
                                              also=leg.also, expected=leg.expected, actual=0, requests=0,
                                              started_at=leg.started_at, finished_at=now, traded=Actual())
    haul.actual, haul.requests, haul.finished_at = haul.actual + money, haul.requests + leg.requests, now
    _record(haul, leg, rows)
    idle = not trades and leg.stage != "look"  # a look only reads the price
    if failed or idle:
        pause = now + timedelta(seconds=cfg.failure_pause)
        state.avoid[f"{ship} {leg.buy if leg.side == 'buy' else leg.sell}"] = pause
        state.notes[ship] = f"the {leg.side} leg traded nothing: {failed or 'the price had moved'}"
    else:
        state.notes.pop(ship, None)
    if leg.side == "sell":
        haul.sell = leg.sell
        state.open[ship] = haul
    elif trades:
        haul.paid, haul.planned = _paid(trades), leg.sell
        state.open[ship] = haul
    elif haul.actual:
        state.finish(haul)
    return leg, bool(failed or idle)


def _record(haul: Haul, leg: Running, rows: list) -> None:
    """The order's plan and ledger rows, kept for `gap.py`."""
    if haul.traded is not None:
        haul.traded.add(rows)
    if leg.side == "buy":
        haul.plan = leg.plan
    elif leg.plan is not None and leg.stage != "lot":  # a transaction's order repeats its market's plan
        haul.sale_plans = [*haul.sale_plans, leg.plan]


def _paid(trades: list) -> dict[str, int]:
    """good -> what a unit of it cost."""
    goods = {e.good for e in trades}
    return {g: round(-sum(e.amount for e in trades if e.good == g)
                     / max(1, sum(e.units for e in trades if e.good == g))) for g in goods}
