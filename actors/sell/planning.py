"""SellCargo's route planning (`route=True`): the sale route from cached prices, moved by our own trades."""
from typing import Any, Iterable

from actors.sell.plan import SellCargoState
from actors.sell.route import plan_sales
from actors.trade import (
    PRICE_STEP,
    Flow,
    adjusted,
    cached_coords,
    cached_quotes,
    fuel_price_of,
    ledger_flows,
    pending_flows,
)
from runtime.actor import StepContext


def plan_route(s: SellCargoState, ctx: StepContext) -> None:
    """Plan once, at the first read: the route's markets in order, each good's market; goods no known market buys
    are jettisoned (`jettison_unsold`) or kept."""
    reader = getattr(ctx.cache, "reader", None)
    goods = {g: n for g, n in s.cargo.items() if g not in s.keep and n > 0}
    s.planned = True
    if reader is None or not hasattr(reader, "system_prices"):
        s.kept.update(goods)
        return
    quotes = cached_quotes(reader, s.system, since=None)
    since = min((q.at for q in quotes), default=ctx.clock.now())
    quotes = adjusted(quotes, ledger_flows(reader, since) + _pending(s, ctx), PRICE_STEP)
    priced = {q.good for q in quotes}
    listed = {g: reader.markets_trading(g, system=s.system) for g in goods if g not in priced}
    plan = plan_sales(goods, s.location, quotes, listed, cached_coords(reader, s.system), s.speed,
                      s.time_value or 0.0, fuel_price_of(quotes), PRICE_STEP)
    s.plan, s.order, s.planned_value = dict(plan.assign), list(plan.order), round(plan.value)
    for good in plan.jettison:
        if s.jettison_unsold:
            s.to_jettison.append(good)
        else:
            s.kept[good] = goods[good]


def _pending(s: SellCargoState, ctx: StepContext) -> list[Flow]:
    """What the other running trade actors and sale routes will still buy and sell (against herding)."""
    running = ctx.supervisor.running() if ctx.supervisor is not None else []
    nodes = [node for state in running for node in state.walk()]
    return pending_flows(nodes, s.actor_id) + sale_flows(nodes, s.actor_id)


def sale_flows(states: Iterable[Any], own_id: str) -> list[Flow]:
    """The units other running SellCargo routes will still sell, at their planned markets."""
    return [Flow(market, good, -state.cargo.get(good, 0)) for state in states
            if isinstance(state, SellCargoState) and state.actor_id != own_id and not state.finished
            for good, market in state.plan.items() if state.cargo.get(good, 0) > 0]
