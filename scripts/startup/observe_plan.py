"""The reads behind the gate plan: the supply chain and each gate material's exporting markets."""
from typing import TYPE_CHECKING, Any

from scripts.startup.plan import Maker, pick_maker

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_plan(obs: "Observation", reader: Any) -> None:
    """Fill `obs.chain` (None until read) and `obs.makers` for every material still missing (`obs.gate_needs`)."""
    cached = reader.supply_chain()
    obs.chain = cached.value if cached is not None else None
    goods = list(obs.gate_needs or {})
    for good in list(goods):  # and the makers of the inputs a maker buys elsewhere (their own inputs are fed there)
        goods += [i for i in (obs.chain.inputs(good) if obs.chain else []) if i in obs.chain.exportToImportMap]
    for good in dict.fromkeys(goods):
        obs.makers[good] = [_maker(reader, market, good) for market in
                            reader.markets_trading(good, system=obs.system, listing="EXPORT")]
    best = [pick_maker(obs.makers.get(g, [])) for g in obs.gate_needs or {}]
    obs.watch = list(dict.fromkeys(m.market for m in best if m is not None))


def _maker(reader: Any, market: str, good: str) -> Maker:
    view = reader.market(market)
    seen = next((g for g in (view.market.tradeGoods or []) if g.symbol == good), None) if view else None
    return Maker(market=market, supply=seen and seen.supply, activity=seen and seen.activity,
                 price=seen and seen.purchasePrice)
