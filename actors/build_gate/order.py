"""Which material the free buyers go to first: the one whose price has risen least since it was first read."""
from typing import Any

from actors.build_gate.state import BuildGateState
from runtime.actor import StepContext


def by_price_ratio(s: BuildGateState, ctx: StepContext, seller_of: Any) -> list[tuple[str, int]]:
    """`remaining` as (good, units), ordered by current price / base price, lowest first (no price known: 1). The
    base is the first price read at the good's seller, kept on the state. `seller_of`: plan.choose_seller."""
    return sorted(s.remaining.items(), key=lambda item: _ratio(s, ctx, seller_of(s, ctx, item[0]), item[0]))


def _ratio(s: BuildGateState, ctx: StepContext, seller: tuple | None, good: str) -> float:
    if seller is None or seller[1] is None:
        return 1.0
    market, price = seller[0], seller[1]
    base = s.base_prices.get(good)
    if base is None:
        base = s.base_prices[good] = _first_price(ctx, market, good) or price
    return price / base


def _first_price(ctx: StepContext, market: str, good: str) -> int | None:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "price_history"):
        return None
    seen = reader.price_history(market=market, good=good, limit=None)
    return seen[0].purchase_price if seen else None
