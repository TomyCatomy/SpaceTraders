"""Cargo found aboard at planning (a run that failed before selling it): deliver what an open contract wants; sell
what the planned round would not sell itself. Then plan again."""
from actors.deliver import DeliverContractState
from actors.trade.state import TradePhase, TradeState
from runtime.actor import Call, Outcome, StepContext

_KEPT = "FUEL"  # the trips' own reserve, never sold


def holds_goods(reader, ship) -> bool:
    """Whether the cached hold of `ship` (ShipInfo) has anything to deliver or sell."""
    cached = reader.ship(ship.symbol) if ship.cargo_units > 0 else None
    return cached is not None and any(item.symbol != _KEPT for item in cached.value.cargo.inventory)


def unload(s: TradeState, ctx: StepContext, planned: str | None) -> Outcome | None:
    """The next thing to do with the goods aboard before the round of `planned` (a good, None: no route), each tried
    once per run; None: go on."""
    from actors.sell import SellCargoState  # late: actors.sell imports actors.trade

    goods = [good for good, units in s.cargo.items() if good != _KEPT and units > 0]
    if not goods:
        return None
    for contract_id, good in _wanted(ctx, goods):
        key = f"{contract_id}:{good}"
        if key not in s.unloaded:
            s.unloaded.append(key)
            return Call(DeliverContractState(ship=s.ship, contract_id=contract_id, good=good, burn=s.burn),
                        then=TradePhase.SHIP)
    if planned in goods or "sell" in s.unloaded:  # the round buys more of it and sells it all
        return None
    s.unloaded.append("sell")
    return Call(SellCargoState(ship=s.ship, route=True, burn=s.burn), then=TradePhase.SHIP)


def _wanted(ctx: StepContext, goods: list[str]) -> list[tuple[str, str]]:
    """(contract id, good) for each good aboard that an accepted, unfulfilled, unexpired contract still needs."""
    reader = getattr(ctx.cache, "reader", None)
    cached = reader.contracts() if hasattr(reader, "contracts") else []
    now = ctx.clock.now()
    return [(c.id, t.tradeSymbol) for c in (row.value for row in cached)
            if c.type == "PROCUREMENT" and c.accepted and not c.fulfilled and c.terms.deadline > now
            for t in c.terms.deliver or [] if t.tradeSymbol in goods and t.unitsFulfilled < t.unitsRequired]
