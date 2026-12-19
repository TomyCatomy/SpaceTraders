"""How a trade round moves on: what the steps learn and which phase comes next."""
from datetime import datetime

from actors.trade.lean import terms
from actors.trade.legs import _leg
from actors.trade.plan import TradePlan
from actors.trade.quotes import NO_TRADE_COOLDOWN, Quote, cached_quotes, market_quotes, merge_quotes
from actors.trade.state import _IDLE, TradePhase, TradeState, _Idle
from actors.travel import TravelState
from models.fleet.ship import Ship, ShipCargo
from models.systems.market import Market
from runtime.actor import Call, Outcome, StepContext


def _see_ship(s: TradeState, ship: Ship) -> None:
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    s.fuel, s.fuel_capacity, s.speed = ship.fuel.current, ship.fuel.capacity, ship.engine.speed
    _see_cargo(s, ship.cargo)
    s.price = s.trade_volume = s.credits = s.cash = None


def _see_cargo(s: TradeState, cargo: ShipCargo) -> None:
    s.cargo_capacity = cargo.capacity
    s.cargo = {item.symbol: item.units for item in cargo.inventory}


def _free(s: TradeState) -> int:
    return s.cargo_capacity - sum(s.cargo.values())


def _docked_at(s: TradeState, waypoint: str) -> bool:
    return s.location == waypoint and s.nav_status == "DOCKED"


def _travel(s: TradeState, dest: str) -> Outcome:
    """To `dest`, docked. With `burn`, the trip is valued at the plan's profit per second (`time_value`), so the
    router burns where the round's time is worth the fuel, as the plan priced it."""
    s.price = s.trade_volume = s.credits = s.cash = None
    valued = dict(time_value=max(0, s.plan.profit) / s.plan.seconds, fuel_price=s.plan.fuel_price) if s.burn else {}
    trip = TravelState(ship=s.ship, dest=dest, dock=True, allow_burn=s.burn, allow_jump=s.cross_system, **valued)
    return Call(trip, then=TradePhase.ARRIVED)


def _drop_plan(s: TradeState, why: str) -> None:
    """Give up this plan (nothing of it bought); PLAN chooses again, with what was just learnt."""
    s.plan, s.target_units, s.selling, s.reason = None, 0, False, why
    s.replans += 1


def _start_selling(s: TradeState) -> None:
    s.selling, s.price, s.trade_volume = True, None, None


def _next(s: TradeState) -> Outcome:
    """What to do next, from the ship's cargo as last seen, the target and whether the round is selling."""
    if s.plan is None:
        return _next_round(s)
    return _next_sale(s) if s.selling else _next_purchase(s)


def _next_round(s: TradeState) -> Outcome:
    if s.rounds is not None and s.rounds_done >= s.rounds:
        return None
    return TradePhase.CREDITS if s.credits is None else TradePhase.PLAN


def _next_sale(s: TradeState) -> Outcome:
    if s.cargo.get(s.plan.good, 0) == 0:  # round done
        s.rounds_done += 1
        s.plan, s.target_units, s.selling, s.replans = None, 0, False, 0
        s.price = s.trade_volume = None
        return _next(s)
    if not _docked_at(s, s.plan.sell_market):
        return _travel(s, s.plan.sell_market)
    return TradePhase.MARKET if s.price is None else TradePhase.SELL


def _next_purchase(s: TradeState) -> Outcome:
    if s.cargo.get(s.plan.good, 0) >= s.target_units or _free(s) <= 0:
        return _sell_now(s)
    if not _docked_at(s, s.plan.buy_market):
        return _travel(s, s.plan.buy_market)
    if s.price is None or s.credits is None:
        return TradePhase.MARKET if s.price is None else TradePhase.CREDITS
    why = _no_purchase(s)
    return TradePhase.BUY if why is None else _give_up_buying(s, why)


def _no_purchase(s: TradeState) -> str | None:
    """Why no unit can be bought now: it would earn nothing, or the credits above the reserve buy none."""
    plan = s.plan
    if s.price >= plan.sell_price:
        return f"{plan.good} at {plan.buy_market} costs {s.price}, no less than {plan.sell_price}"
    if _units_to_buy(s) <= 0:
        return f"{s.spendable} credits buy no {plan.good} at {s.price} above the reserve {terms(s)[0]}"
    return None


def _give_up_buying(s: TradeState, why: str) -> Outcome:
    """Sell what was bought; with nothing bought, drop the plan (`why`)."""
    if s.cargo.get(s.plan.good, 0):
        return _sell_now(s)
    _drop_plan(s, why)
    return _next(s)


def _sell_now(s: TradeState) -> Outcome:
    _start_selling(s)
    return _next(s)


def _units_to_buy(s: TradeState) -> int:
    affordable = max(0, s.spendable - terms(s)[0]) // s.price
    return min(s.trade_volume, s.target_units - s.cargo.get(s.plan.good, 0), _free(s), affordable)


def _learn(s: TradeState, market: Market, at: datetime) -> None:
    quotes = market_quotes(market, at)
    if quotes:
        s.quotes[market.symbol] = {q.good: q for q in quotes}


def _known_quotes(s: TradeState, ctx: StepContext, since: datetime, systems: list[str]) -> list[Quote]:
    own = [q for goods in s.quotes.values() for q in goods.values() if q.at >= since]
    s.quotes = {m: {g: q for g, q in goods.items() if q.at >= since} for m, goods in s.quotes.items()}
    s.quotes = {m: goods for m, goods in s.quotes.items() if goods}
    reader = getattr(ctx.cache, "reader", None)
    return merge_quotes(*(cached_quotes(reader, system, since) for system in systems), own)


def _stop(s: TradeState, ctx: StepContext, why: str) -> Outcome:
    s.reason, s.ran_out = why, True
    if s.rounds_done == 0:
        _IDLE[s.ship] = _Idle(ctx.clock.now() + NO_TRADE_COOLDOWN, ctx.clock, why)
    return None


def _share_of_second_leg(s: TradeState, plan: TradePlan) -> float:
    """The part of the plan's fuel the buy -> sell flight burns (the first leg is flown by now)."""
    if plan.fuel <= 0:
        return 0.0
    if plan.leg_fuel is not None:
        return plan.leg_fuel[1] / plan.fuel
    fuel, _, _ = _leg(s.coords, plan.buy_market, plan.sell_market, s.speed, s.fuel_capacity, plan.modes[1])
    return min(1.0, fuel / plan.fuel)
