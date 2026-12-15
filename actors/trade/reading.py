"""What TradeRoute's steps make of a fresh market read, a transaction and the known quotes."""
import math
from fractions import Fraction

from actors.trade.impact import adjusted, ledger_flows, pending_flows
from actors.trade.lean import terms
from actors.trade.plan import TradePlan, plan_trades, trade_units
from actors.trade.quotes import BUYABLE, TradeError
from actors.trade.rounds import (
    _drop_plan,
    _free,
    _known_quotes,
    _next,
    _see_cargo,
    _share_of_second_leg,
    _start_selling,
)
from actors.trade.state import TradeState
from actors.trade.systems import trade_coords, trade_links, trade_systems
from models.systems.market import TradeGood
from runtime.actor import Outcome, StepContext


def _plans(s: TradeState, ctx: StepContext) -> list[TradePlan]:
    since, reader = ctx.clock.now() - s.price_max_age, getattr(ctx.cache, "reader", None)
    s.links = trade_links(reader, s.home or s.system, s.cross_system, s.jump_cooldown) or []
    systems = trade_systems(s.system, s.links)
    coords = trade_coords(reader, systems, s.coords) if s.cross_system else s.coords
    quotes = adjusted(_known_quotes(s, ctx, since, systems), _flows(s, ctx, since), s.price_step)
    return plan_trades(quotes, coords, s.location, free_cargo=_free(s), credits=s.spendable, speed=s.speed,
                       fuel_capacity=s.fuel_capacity, credit_reserve=terms(s)[0], min_profit=terms(s)[1],
                       max_batches=s.max_batches, price_step=s.price_step, burn=s.burn, jumps=s.links or None)


def _flows(s: TradeState, ctx: StepContext, since):
    """Our trades since `since` and the other trade actors' pending plans (actors/trade/impact.py)."""
    running = ctx.supervisor.running() if ctx.supervisor is not None else []
    nodes = [node for state in running for node in state.walk()]  # trade actors called by others too
    return ledger_flows(getattr(ctx.cache, "reader", None), since) + pending_flows(nodes, s.actor_id)


def _sale_price(s: TradeState, trade: TradeGood | None) -> Outcome:
    if trade is None:
        held = s.cargo.get(s.plan.good, 0)
        raise TradeError(f"{s.plan.good} is not traded at {s.location}; {held} units stay aboard {s.ship}")
    s.price, s.trade_volume = trade.sellPrice, trade.tradeVolume
    return _next(s)


def _purchase_price(s: TradeState, trade: TradeGood | None) -> Outcome:
    held = s.cargo.get(s.plan.good, 0)
    if trade is None or trade.type not in BUYABLE:
        if held:
            _start_selling(s)
        else:
            _drop_plan(s, f"{s.plan.good} is not for sale at {s.location}")
    elif not held and not _still_pays(s, trade):  # re-check the whole round with the fresh price; the trip is sunk
        plan = s.plan
        _drop_plan(s, f"margin gone: {plan.good} costs {trade.purchasePrice} at {s.location} "
                      f"(planned {plan.buy_price}), sells for about {plan.sell_price} at {plan.sell_market}")
    else:
        s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _next(s)


def _still_pays(s: TradeState, trade: TradeGood) -> bool:
    plan = s.plan
    units, cost, revenue = trade_units(trade.purchasePrice, trade.tradeVolume, plan.sell_price, plan.sell_volume,
                                       s.target_units, math.inf, s.max_batches, s.price_step)
    rest = math.ceil(plan.fuel_cost * _share_of_second_leg(s, plan)) + plan.jump_costs[1]
    return revenue - cost - rest >= terms(s)[1]


def _bought(s: TradeState, result) -> None:
    _see_trade(s, result)
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    s.profit = s.earned - s.spent
    # The next transaction's price is unknown until read: assume it moved by price_step.
    s.price = math.ceil(result.transaction.pricePerUnit * (1 + Fraction(str(s.price_step))))


def _sold(s: TradeState, result) -> None:
    _see_trade(s, result)
    s.sold += result.transaction.units
    s.earned += result.transaction.totalPrice
    s.profit = s.earned - s.spent
    s.price = result.transaction.pricePerUnit


def _see_trade(s: TradeState, result) -> None:
    _see_cargo(s, result.cargo)
    s.credits = result.agent.credits
