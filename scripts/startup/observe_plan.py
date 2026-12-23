"""The reads behind the gate plan: the supply chain and each gate material's exporting markets."""
from typing import TYPE_CHECKING

from actors.extract import SIPHON
from actors.extraction.rank import SIPHON_GOODS
from scripts.startup.api import Market
from scripts.startup.plan import Maker, pick_maker
from scripts.startup.snapshot import Snapshot

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_plan(obs: "Observation", snap: Snapshot) -> None:
    """Fill `obs.chain` (None until read) and `obs.makers` for every material still missing (`obs.gate_needs`)."""
    obs.chain = snap.supply_chain
    obs.mined = _mined(obs, snap)
    goods = list(obs.gate_needs or {})
    for good in list(goods):  # and the makers of the inputs a maker buys elsewhere (their own inputs are fed there)
        goods += [i for i in (obs.chain.inputs(good) if obs.chain else []) if i in obs.chain.exportToImportMap]
    for good in dict.fromkeys(goods):
        obs.makers[good] = [_maker(market, good) for market in snap.markets if market.listing(good) == "EXPORT"]
    for good in _inputs(obs):
        obs.traders[good] = _traders(snap, good)
    best = [pick_maker(obs.makers.get(g, [])) for g in obs.gate_needs or {}]
    obs.watch = list(dict.fromkeys(m.market for m in best if m is not None))


def _mined(obs: "Observation", snap: Snapshot) -> set[str]:
    """The goods some running extraction site yields: a gas giant's gases; at an asteroid what its valid surveys
    show, or it has been seen to yield."""
    goods: set[str] = set()
    for op in obs.of_kind("extraction"):
        for site in (s for s in op.sites if s.extractors):
            if site.mode == SIPHON:
                goods.update(SIPHON_GOODS)
                continue
            for survey in (s for s in snap.surveys if s.waypoint == site.waypoint):
                goods.update(survey.deposits)
            goods.update(op.site_goods.get(site.waypoint, []))
    return goods


def _inputs(obs: "Observation") -> list[str]:
    """What the gate's makers, and the makers of their bought inputs, are made from."""
    if obs.chain is None:
        return []
    goods = list(obs.makers)
    goods += [i for good in obs.makers for i in obs.chain.inputs(good)]
    return list(dict.fromkeys(i for good in goods for i in [good, *obs.chain.inputs(good)]
                              if i not in (obs.gate_needs or {}) and i != "EXPLOSIVES"))


def _traders(snap: Snapshot, good: str) -> dict[str, tuple[bool, str | None]]:
    """market -> (whether it sells `good`, its last seen supply of it)."""
    out = {}
    for listing in ("IMPORT", "EXPORT", "EXCHANGE"):
        for market in (m for m in snap.markets if m.listing(good) == listing):
            out[market.symbol] = (listing != "IMPORT", _maker(market, good).supply)
    return out


def _maker(market: Market, good: str) -> Maker:
    seen = next((g for g in (market.tradeGoods or []) if g.symbol == good), None)
    return Maker(market=market.symbol, supply=seen and seen.supply, activity=seen and seen.activity,
                 price=seen and seen.purchasePrice)
