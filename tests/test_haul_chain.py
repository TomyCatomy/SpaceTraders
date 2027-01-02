"""A purchase judged by the trades it starts (`chain`)."""
from dataclasses import replace

from scripts.common.haul.chain import Chain
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Quote, Ship, system_of
from scripts.common.haul.plan import Planner
from scripts.common.haul.universe import Universe

CFG = HaulConfig(age_haircut=0.0, min_profit=1_000, chain=3, chain_min_profit=1_000, chain_reach=0)
NOW = 100_000.0
SHIP = Ship("F1", "X1-A-M", 490, 30)


def universe() -> Universe:
    """A sells IRON (dearest in D, which sells nothing) and COPPER (to H, which sells SILVER back to A)."""
    found = Universe()
    systems = ("X1-A", "X1-D", "X1-H")
    found.coords = {f"{s}-{w}": (x, 0) for s in systems for w, x in (("G", 0), ("M", 100), ("N", 120))}
    for system in systems:
        found.set_gate(system, f"{system}-G", {o: (f"{o}-G", 100) for o in systems if o != system})
    for market, good, listing, price in (("X1-A-M", "IRON", "EXPORT", 1000), ("X1-A-M", "COPPER", "EXPORT", 1000),
                                         ("X1-D-M", "IRON", "IMPORT", 2100), ("X1-H-M", "COPPER", "IMPORT", 2000),
                                         ("X1-H-N", "SILVER", "EXPORT", 1000), ("X1-A-N", "SILVER", "IMPORT", 2000)):
        quotes = found.quotes.get(market, {})
        found.set_market(market, [*quotes.values(), Quote(market, good, listing, price, price - 10, 100, NOW)])
    return found


def planner(cfg: HaulConfig) -> Planner:
    return Planner(universe(), Impact(cfg), cfg, NOW)


def test_the_first_leg_is_the_one_whose_chain_earns_most_not_the_richest_dead_end():
    single = planner(replace(CFG, chain=1)).purchases(SHIP, 10_000_000)[0]
    chained = planner(CFG).purchases(SHIP, 10_000_000)[0]

    assert (single.sell, [lot.good for lot in single.lots]) == ("X1-D-M", ["IRON"])
    assert (chained.sell, [lot.good for lot in chained.lots]) == ("X1-H-M", ["COPPER"])


def test_a_chain_goes_on_from_where_a_leg_ends_and_never_reuses_a_good():
    found = planner(CFG)
    first = found.purchases(SHIP, 10_000_000)[0]

    legs = Chain(found).legs(SHIP, first, 10_000_000)

    assert [lot.good for leg in legs for lot in leg.lots] == ["COPPER", "SILVER", "IRON"]
    used = [(system_of(f.market), f.good, f.side) for leg in legs for f in leg.flows]
    assert len(used) == len(set(used))


def test_nothing_is_started_when_no_chain_expects_the_minimum():
    cfg = replace(CFG, chain_min_profit=10**9, widen_jumps=6)  # nor by the widened search that follows

    assert planner(cfg).purchases(SHIP, 10_000_000) == []


def test_the_chain_minimum_replaces_the_minimum_of_one_trip():
    cfg = replace(CFG, min_profit=10**9)

    assert not planner(replace(cfg, chain=1)).purchases(SHIP, 10_000_000)
    assert planner(cfg).purchases(SHIP, 10_000_000)
