"""A finished order: what the ledger says it made, taken into its haul."""
from datetime import datetime, timedelta

from scripts.common.haul.carry import blank, lot_rows
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.cost import paid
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
    kind = "PURCHASE" if leg.side == "buy" else "SELL"
    trades = [e for e in rows if e.kind == kind and e.good not in SKIP]  # the order's, whoever's the goods are
    rows, requests = lot_rows(state, ship, leg.goods if leg.side == "sell" else None, rows, leg.requests)
    money = sum(e.amount for e in rows)
    held, aboard = state.open.pop(ship, None), None
    if leg.side == "buy" and held is not None and blank(held):
        held, aboard = None, held  # only carried goods aboard: the purchase is a new haul
    haul = held or Haul(ship=ship, buy=leg.buy, sell=leg.sell, goods=leg.goods, also=leg.also,
                        expected=leg.expected, discounted=leg.discounted, actual=0, requests=0,
                        started_at=leg.started_at, finished_at=now, traded=Actual())
    haul.actual, haul.requests, haul.finished_at = haul.actual + money, haul.requests + requests, now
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
        if held is not None:
            _join(haul, leg)
        before = aboard.paid if aboard else haul.paid
        haul.paid, haul.planned = {**before, **paid(trades)}, leg.sell
        state.open[ship] = haul
    elif held is not None:
        state.open[ship] = haul  # nothing more bought: what is aboard keeps its record
    else:
        if haul.actual:
            state.finish(haul)
        if aboard is not None:
            state.open[ship] = aboard
    return leg, bool(failed or idle)


def _record(haul: Haul, leg: Running, rows: list) -> None:
    """The order's plan and ledger rows, kept for `gap.py`."""
    if haul.traded is not None:
        haul.traded.add(rows)
    if leg.side == "buy":
        haul.plan = leg.plan
    elif leg.plan is not None and leg.stage != "lot":  # a transaction's order repeats its market's plan
        haul.sale_plans = [*haul.sale_plans, leg.plan]


def _join(haul: Haul, leg: Running) -> None:
    """A further purchase into an open haul: one record until all of it is sold. Its plan covers only a part, so it is
    left out of the gap report."""
    haul.buy, haul.sell, haul.also, haul.expected = leg.buy, leg.sell, leg.also, leg.expected
    haul.discounted = leg.discounted
    haul.goods = sorted({*haul.goods, *leg.goods})
    haul.refused, haul.tries, haul.plan = [], 0, None
