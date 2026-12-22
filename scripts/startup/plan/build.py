"""Build a GatePlan from what is read: the construction site, the supply chain and the makers' markets (pure)."""
from datetime import datetime

from models.systems.supply_chain import SupplyChain
from scripts.startup.plan.model import BUY, EXTRACT, GatePlan, InputPlan, Maker, MaterialPlan

SUPPLY_ORDER = ["SCARCE", "LIMITED", "MODERATE", "HIGH", "ABUNDANT"]


def source_of(good: str, chain: SupplyChain) -> str:
    """Raw goods must be mined or siphoned; the rest is bought. The chain lists ores, crystals and sand as made from
    EXPLOSIVES alone, which no market needs for them: that, or not being listed at all, is raw."""
    return EXTRACT if set(chain.inputs(good)) <= {"EXPLOSIVES"} else BUY


def wanted_goods(plan: GatePlan, chain: SupplyChain | None) -> list[str]:
    """What the extraction should yield for the plan: its `extract` inputs, and the raw goods the bought inputs are
    made from (IRON_ORE for IRON: mined and sold where it is refined, which keeps that input cheap)."""
    out = [i.good for i in plan.materials_inputs() if i.source == EXTRACT]
    for item in plan.materials_inputs():
        if item.source == BUY and chain is not None:
            out += [g for g in chain.inputs(item.good) if source_of(g, chain) == EXTRACT]
    return list(dict.fromkeys(out))


def pick_maker(candidates: list[Maker]) -> Maker | None:
    """The exporter with the best known supply (unknown last), then the lowest price, then the symbol."""
    def rank(m: Maker):
        level = SUPPLY_ORDER.index(m.supply) if m.supply in SUPPLY_ORDER else -1
        return -level, m.price if m.price is not None else 1 << 60, m.market
    return min(candidates, key=rank, default=None)


def build_plan(now: datetime, gate: str, needs: dict[str, int], chain: SupplyChain | None,
               makers: dict[str, list[Maker]], resting: dict[str, int]) -> GatePlan:
    """One MaterialPlan per material still needed (in the order given); no chain: no inputs known."""
    materials = [MaterialPlan(good=good, units=units, maker=pick_maker(makers.get(good, [])),
                              inputs=[InputPlan(good=i, source=source_of(i, chain), maker=pick_maker(makers.get(i, [])))
                                      for i in (chain.inputs(good) if chain else [])],
                              resting=resting.get(good)) for good, units in needs.items()]
    return GatePlan(built_at=now, gate=gate, materials=materials)


def merge_plans(old: GatePlan, fresh: GatePlan) -> GatePlan:
    """`fresh` with the baseline of `old`: its `built_at` and each known material's units, and any maker (of a material
    or of an input) that `fresh` does not show but `old` had."""
    before = {m.good: m for m in old.materials}
    materials = []
    for m in fresh.materials:
        was = before.get(m.good)
        if was is None:
            materials.append(m)
            continue
        kept = {i.good: i.maker for i in was.inputs}
        inputs = [i if i.maker is not None else i.model_copy(update={"maker": kept.get(i.good)}) for i in m.inputs]
        materials.append(m.model_copy(update={"units": was.units, "maker": m.maker or was.maker, "inputs": inputs}))
    return fresh.model_copy(update={"built_at": old.built_at, "materials": materials})
