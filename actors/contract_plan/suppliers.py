"""Building one supplier per source, and the phase that comes next."""
from actors.contract import ContractState
from actors.contract_plan.sources import _open_goods, _plan_sources
from actors.contract_plan.state import ContractPlanState, PlanPhase
from actors.cyclical import CyclicalState
from actors.mining import MineGoodState
from actors.multi_step import MultiStepSupplierState
from actors.sell import SellCargoState
from actors.supply import DirectTradeSupplierState, SupplierState
from actors.travel import TravelState
from runtime.actor import Call, Outcome, StepContext


def _go(dest: str) -> TravelState:
    """An intra-system trip for a cyclical part (the ship is filled in when it runs)."""
    return TravelState(ship="", dest=dest, dock=False)


def build_suppliers(s: ContractPlanState) -> list[SupplierState]:
    """
    The suppliers for the goods still needed. A bought good: one DirectTradeSupplier per buying ship (the ship, then
    `buyers`) at its seller. A mined good: one MultiStepSupplier with every miner (each `MineGood` at the good's
    asteroid) and, with `haulers`, a second step of haulers that take it over at the asteroid. Ships are shared by
    the suppliers; FulfillContract runs one batch per ship at a time.

    Every ship's cyclical actor gets its parts here: a cycle is a trip from where it starts (the market, the asteroid)
    to the contract, so `init` takes the ship to that beginning point and `reset` brings it back there (the trip the
    other way); `terminate` sells what is left aboard (`SellCargo`).
    """
    goods = list(dict.fromkeys(t.tradeSymbol for t in _open_goods(s)))
    suppliers: list[SupplierState] = []
    for good in goods:
        if good in s.mines:
            mine = s.mines[good]
            parts = dict(init=_go(mine), reset=_go(mine), terminate=SellCargoState(ship=""))
            steps = [[CyclicalState(ship=ship, task=MineGoodState(good=good, at=mine, units=0), **parts)
                      for ship in s.miners]]
            if s.haulers:  # they take the good over at the asteroid (the meeting point)
                steps.append([CyclicalState(ship=ship, **parts) for ship in s.haulers])
            suppliers.append(MultiStepSupplierState(good=good, steps=steps))
        else:
            market = s.sellers[good]
            suppliers += [DirectTradeSupplierState(good=good, ship=ship, market=market,
                                                   max_unit_price=s.max_unit_price, init=_go(market),
                                                   reset=_go(market), terminate=SellCargoState(ship=""))
                          for ship in [s.ship, *s.buyers]]
    return suppliers


def _learn_cached_prices(s: ContractPlanState, ctx: StepContext) -> None:
    """Add recent prices of the contract's goods from the cache (filled by scouting ships), if there is one."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "cheapest"):
        return
    since = ctx.clock.now() - s.price_max_age
    for good in {t.tradeSymbol for t in s.deliveries}:
        for price in reader.cheapest(good, system=s.system, since=since):
            if price.listing != "IMPORT" and good in s.sells.get(price.market, {}):
                s.prices_seen.setdefault(price.market, {}).setdefault(good, price.purchase_price)


def _next(s: ContractPlanState, ctx: StepContext) -> Outcome:
    if s.fulfilled:
        return None
    if not s.markets_read:
        return PlanPhase.WAYPOINTS  # then every market, one per step
    _plan_sources(s, ctx)  # every good must have a source before we commit to the contract
    if not s.accepted:
        return PlanPhase.ACCEPT
    haul = ContractState(contract_id=s.contract_id, suppliers=build_suppliers(s))
    return Call(haul, then=PlanPhase.HAULED)
