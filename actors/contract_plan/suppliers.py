"""Building one supplier per source, and the phase that comes next."""
from actors.contract import ContractState
from actors.contract_plan.limits import unit_limits
from actors.contract_plan.loans import _ask_to_borrow
from actors.contract_plan.margin import note_margin
from actors.contract_plan.sources import _open_goods, _plan_sources
from actors.contract_plan.state import ContractPlanState, PlanPhase
from actors.cyclical import CyclicalState
from actors.mining import MineGoodState
from actors.multi_step import MultiStepSupplierState
from actors.sell import SellCargoState
from actors.supply import DirectTradeSupplierState, SupplierState
from actors.travel import TravelState
from models.systems.market import Market
from runtime.actor import Call, Outcome, StepContext


def _go(s: ContractPlanState, dest: str) -> TravelState:
    """An intra-system trip for a cyclical part (the ship is filled in when it runs)."""
    return TravelState(ship="", dest=dest, dock=False, allow_burn=s.burn, time_value=s.time_value)


def _sell(s: ContractPlanState) -> SellCargoState:
    """The `terminate` part: sell what is left aboard (the ship is filled in when it runs)."""
    return SellCargoState(ship="", burn=s.burn, time_value=s.time_value)


def build_suppliers(s: ContractPlanState) -> list[SupplierState]:
    """
    The suppliers for the goods still needed. A bought good: one DirectTradeSupplier per buying ship (the ship, then
    `buyers`) at its seller, paced by the contract's payment per unit (`unit_limits`, limits.py: a soft
    `pace_above`; an explicit `max_unit_price` replaces it as the one, hard, limit). A mined
    good: one MultiStepSupplier with every miner (each `MineGood` at the good's asteroid) and, with `haulers`, a
    second step of haulers that take it over at the asteroid. Ships are shared by the suppliers; FulfillContract runs
    one batch per ship at a time, and no more limited buyers per market than can buy under the limit.

    Every ship's cyclical actor gets its parts here: a cycle is a trip from where it starts (the market, the asteroid)
    to the contract, so `init` takes the ship to that beginning point and `reset` brings it back there (the trip the
    other way); `terminate` sells what is left aboard (`SellCargo`).

    `burn` and `time_value` (the plan's travel settings) go into every part built here (trips, SellCargo,
    MineGood) and into the suppliers, which pass them to the parts they build (BuyGood, the stand-by states);
    FulfillContract passes them to the drop-offs.
    """
    goods, limits = list(dict.fromkeys(t.tradeSymbol for t in _open_goods(s))), unit_limits(s)
    return [supplier for good in goods for supplier in
            ([_mining_supplier(s, good)] if good in s.mines else _trade_suppliers(s, good, limits.get(good)))]


def _mining_supplier(s: ContractPlanState, good: str) -> SupplierState:
    mine = s.mines[good]
    parts = dict(init=_go(s, mine), reset=_go(s, mine), terminate=_sell(s))
    task = MineGoodState(good=good, at=mine, units=0, burn=s.burn, time_value=s.time_value)
    steps = [[CyclicalState(ship=ship, task=task, **parts) for ship in s.miners]]
    if s.haulers:  # they take the good over at the asteroid (the meeting point)
        steps.append([CyclicalState(ship=ship, **parts) for ship in s.haulers])
    return MultiStepSupplierState(good=good, steps=steps, burn=s.burn, time_value=s.time_value)


def _trade_suppliers(s: ContractPlanState, good: str, limit: int | None) -> list[SupplierState]:
    market, hard = s.sellers[good], s.max_unit_price is not None  # an explicit limit replaces the payment's
    return [DirectTradeSupplierState(good=good, ship=ship, market=market, max_unit_price=s.max_unit_price,
                                     pace_above=None if hard else limit,
                                     init=_go(s, market), reset=_go(s, market), burn=s.burn, time_value=s.time_value,
                                     terminate=_sell(s))
            for ship in [s.ship, *s.buyers]]


def _learn_cached_prices(s: ContractPlanState, ctx: StepContext) -> None:
    """Add recent prices of the contract's goods from the cache (filled by scouting ships), if there is one."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "cheapest"):
        return
    since = ctx.clock.now() - s.price_max_age
    for good in {t.tradeSymbol for t in s.deliveries}:
        _learn_prices(s, good, reader.cheapest(good, system=s.system, since=since))


def _learn_prices(s: ContractPlanState, good: str, prices: list) -> None:
    for price in prices:
        if price.listing != "IMPORT" and good in s.sells.get(price.market, {}):
            s.prices_seen.setdefault(price.market, {}).setdefault(good, price.purchase_price)


def _next(s: ContractPlanState, ctx: StepContext) -> Outcome:
    if s.fulfilled:
        return None
    if not s.markets_read:
        return PlanPhase.WAYPOINTS  # then every market, one per step
    _plan_sources(s, ctx)  # every good must have a source before we commit to the contract
    if _ask_to_borrow(s, ctx):
        return PlanPhase.BORROW
    note_margin(s)  # the profit check: recorded, never a reason to wait (margin.py)
    if not s.accepted:
        return PlanPhase.ACCEPT
    haul = ContractState(contract_id=s.contract_id, suppliers=build_suppliers(s), burn=s.burn,
                         time_value=s.time_value)
    return Call(haul, then=PlanPhase.HAULED)


def _see_market(s: ContractPlanState, waypoint: str, market: Market, recent: bool) -> None:
    """What `market` sells; with prices `recent` enough (a ship of ours was there), those of the contract's goods."""
    sells = {item.symbol: "EXCHANGE" for item in market.exchange} | {item.symbol: "EXPORT" for item in market.exports}
    s.sells[waypoint] = sells
    if market.tradeGoods and recent:
        wanted = {t.tradeSymbol for t in s.deliveries}
        prices = {g.symbol: g.purchasePrice for g in market.tradeGoods if g.symbol in sells and g.symbol in wanted}
        if prices:
            s.prices_seen[waypoint] = prices
