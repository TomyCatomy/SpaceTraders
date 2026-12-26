"""What TradeRoute's steps make of a fresh market read, a transaction and the known quotes."""
import math
from fractions import Fraction

from actors.trade.impact import adjusted, ledger_flows, pending_flows
from actors.trade.lean import min_profit_of
from actors.trade.legs import _leg
from actors.trade.lookahead import best_first_trade
from actors.trade.plan import TradePlan, plan_trades, trade_units
from actors.trade.quotes import BUYABLE, TradeError
from actors.trade.rounds import (
    _drop_plan,
    _free,
    _known_quotes,
    _next,
    _see_cargo,
    _start_selling,
)
from actors.trade.state import TradeState
from actors.trade.systems import expected_sale, sell_only, trade_coords, trade_reach
from actors.trade.universe import Universe
from models.systems.market import TradeGood
from runtime.actor import Outcome, StepContext


async def _plans(s: TradeState, ctx: StepContext) -> list[TradePlan]:
    since, reader = ctx.clock.now() - s.price_max_age, getattr(ctx.cache, "reader", None)
    if s.cross_system and s.lookahead > 1 and reader is not None:
        return await _looked_ahead(s, ctx, since, reader)
    reach = trade_reach(reader, s.system, s.cross_system, s.max_jumps, s.jump_cooldown)
    systems = reach.systems(s.system)
    quotes = adjusted(_known_quotes(s, ctx, since, systems), _flows(s, ctx, since), s.price_step)
    if reach.links:
        quotes = sell_only(quotes, s.system, s.jump_margin)
    plans = plan_trades(quotes, trade_coords(reader, systems, s.coords), s.location, free_cargo=_free(s),
                        credits=s.spendable, speed=s.speed, fuel_capacity=s.fuel_capacity,
                        min_profit=min_profit_of(s), max_batches=s.max_batches, price_step=s.price_step, burn=s.burn,
                        jumps=reach.links or None)
    return reach.routed(plans)


async def _looked_ahead(s: TradeState, ctx: StepContext, since, reader) -> list[TradePlan]:
    """With cross_system: the first trade of the best sequence of `lookahead` trades (lookahead.py)."""
    flows = _flows(s, ctx, since)

    def known(system: str):
        return adjusted(_known_quotes(s, ctx, since, [system]), flows, s.price_step)

    universe = Universe(reader, s.system, known, s.coords or {}, s.jump_margin, s.max_jumps, s.jump_cooldown,
                        free_cargo=_free(s), credits=s.spendable, speed=s.speed, fuel_capacity=s.fuel_capacity,
                        min_profit=min_profit_of(s), max_batches=s.max_batches, price_step=s.price_step, burn=s.burn)
    best = await best_first_trade(universe, s.location, s.lookahead)
    return [] if best is None else [best]


def _see_destination(s: TradeState, ctx: StepContext) -> None:
    """Before buying for another system: a price read there since planning lowers what the plan expects."""
    if s.plan.via and not s.selling:
        s.plan.sell_price = expected_sale(getattr(ctx.cache, "reader", None), s.plan.good, s.plan.sell_market,
                                          s.plan.sell_price, s.jump_margin)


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
    return revenue - cost - rest >= min_profit_of(s)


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


def _share_of_second_leg(s: TradeState, plan: TradePlan) -> float:
    """The part of the plan's fuel the buy -> sell flight burns (the first leg is flown by now)."""
    if plan.fuel <= 0:
        return 0.0
    if plan.leg_fuel is not None:
        return plan.leg_fuel[1] / plan.fuel
    fuel, _, _ = _leg(s.coords, plan.buy_market, plan.sell_market, s.speed, s.fuel_capacity, plan.modes[1])
    return min(1.0, fuel / plan.fuel)
