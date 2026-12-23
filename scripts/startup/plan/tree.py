"""The supply chain walked down from the gate materials (pure): every input of every maker, to any depth."""
from scripts.startup.api import SupplyChain
from scripts.startup.plan.build import pick_maker, source_of
from scripts.startup.plan.model import BUY, EXTRACT, GatePlan, Maker


def chain_goods(chain: SupplyChain | None, roots: list[str]) -> list[str]:
    """`roots` and every good they are made from, down to the raw ones; each once, so a cycle ends."""
    goods = list(dict.fromkeys(roots))
    for good in goods:  # grows while it is walked
        if chain is None or source_of(good, chain) != BUY or good not in chain.exportToImportMap:
            continue
        goods += [i for i in chain.inputs(good) if i not in goods]
    return goods


def wanted_goods(plan: GatePlan, chain: SupplyChain | None, needs: dict[str, int] | None = None) -> list[str]:
    """What the extraction should yield for the plan: its `extract` inputs, and every raw good further down the
    chain of the bought ones (IRON_ORE for IRON: mined and sold where it is refined, which keeps that input cheap).
    With `needs`, only for the materials with units still missing in it."""
    inputs = [i for m in plan.materials if needs is None or needs.get(m.good, 0) > 0 for i in m.inputs]
    out = [i.good for i in inputs if i.source == EXTRACT]
    if chain is not None:
        bought = [i.good for i in inputs if i.source == BUY]
        out += [g for g in chain_goods(chain, bought) if g not in bought and source_of(g, chain) == EXTRACT]
    return list(dict.fromkeys(out))


class Walk:
    """One walk: `found` maps (market, input) -> (source, gate material, depth), in the order first met. A (good,
    maker) is walked again only when reached on a shorter way, so cycles end."""

    def __init__(self, plan: GatePlan, chain: SupplyChain, makers: dict[str, list[Maker]]):
        self.chain, self.makers = chain, makers
        self.gate_goods = {m.good for m in plan.materials}
        self.stored = {i.good: i.maker for m in plan.materials for i in m.inputs if i.maker is not None}
        self.found: dict[tuple[str, str], tuple[str, str, int]] = {}
        self.depths: dict[tuple[str, str], int] = {}

    def down(self, good: str, market: str, material: str, depth: int) -> None:
        """The inputs of `good`, made at `market`: each is a target there, and its own maker is walked next. An input
        the same market makes is not carried there (buying and selling in one place); its inputs still are."""
        if self.depths.get((good, market), depth + 1) <= depth:
            return
        self.depths[good, market] = depth
        for item in self.chain.inputs(good):
            if item in self.gate_goods:  # a gate material is never sold on to another maker
                continue
            source = source_of(item, self.chain)
            local = any(m.market == market for m in self.makers.get(item, []))
            if not local:
                known = self.found.get((market, item))
                if known is None or depth < known[2]:
                    self.found[market, item] = (source, material, depth)
            maker = market if local else self._maker(item)
            if source == BUY and maker is not None:
                self.down(item, maker, material, depth + 1)

    def _maker(self, good: str) -> str | None:
        maker = pick_maker(self.makers.get(good, [])) or self.stored.get(good)
        return None if maker is None else maker.market
