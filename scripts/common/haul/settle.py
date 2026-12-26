"""A finished leg: what the ledger says it made, and what the ship is left with."""
from datetime import datetime, timedelta

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.record import Haul, State

SKIP = ("FUEL",)  # ANTIMATTER is cargo like any good (a jump buys its own, as ledger kind JUMP)


async def settle(hq: HaulHq, state: State, ship: str, failed: str | None, now: datetime, cfg: HaulConfig) -> None:
    """Take the finished leg of `ship` into its haul; `failed`: why the actor did not end well."""
    leg = state.legs.pop(ship)
    rows = await hq.ledger(operation_id=leg.actor_id)
    money = sum(e.amount for e in rows)
    traded = any(e.kind == ("PURCHASE" if leg.side == "buy" else "SELL") and e.good not in SKIP for e in rows)
    haul = state.open.pop(ship, None) or Haul(ship=ship, buy=leg.buy, sell=leg.sell, goods=leg.goods,
                                              expected=leg.expected, actual=0, requests=0,
                                              started_at=leg.started_at, finished_at=now)
    haul.actual, haul.requests, haul.finished_at = haul.actual + money, haul.requests + leg.requests, now
    if failed or not traded:
        pause = now + timedelta(seconds=cfg.failure_pause)
        state.avoid[f"{ship} {leg.buy if leg.side == 'buy' else leg.sell}"] = pause
        state.notes[ship] = f"the {leg.side} leg traded nothing: {failed or 'the price had moved'}"
    else:
        state.notes.pop(ship, None)
    if leg.side == "buy" and traded:
        state.open[ship] = haul
    elif haul.actual or traded:
        haul.sell = leg.sell if leg.side == "sell" else haul.sell
        state.finish(haul)
