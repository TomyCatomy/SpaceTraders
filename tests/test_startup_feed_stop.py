"""A delivered gate material's feeding chain stops; inputs another unfinished material needs go on."""
from support.startup import GATE, config
from support.startup_obs import NOW, observation, pool, progress, views

from actors.extraction import ExtractionState, SiteSpec
from actors.supply_market import SupplyPlanState
from models.systems.supply_chain import SupplyChain
from scripts.startup.api import AddMembers, SetExtractionSale, StopOperation, UpdateOperation
from scripts.startup.phases.feed_stop import wind_down
from scripts.startup.plan import Maker, build_plan, wanted_goods
from scripts.startup.progress import Phase

CHAIN = SupplyChain(exportToImportMap={"ADV": ["ELEC"], "FAB": ["IRON", "COPPER_ORE"], "IRON": ["IRON_ORE"],
                                       "ELEC": ["SILICON", "COPPER_ORE"]})
MAKERS = {good: [Maker(market=market, supply="HIGH")] for good, market in
          [("ADV", "M-ADV"), ("FAB", "M-FAB"), ("ELEC", "M-ELEC"), ("IRON", "M-IRON")]}
EXCLUSIVE = [("M-ADV", "ELEC"), ("M-ELEC", "SILICON"), ("M-ELEC", "COPPER_ORE")]
SHARED = [("M-FAB", "IRON"), ("M-IRON", "IRON_ORE"), ("M-FAB", "COPPER_ORE")]


def plan():
    return build_plan(NOW, GATE, {"FAB": 100, "ADV": 100}, CHAIN, MAKERS, {})


def look(needs, feeds=EXCLUSIVE + SHARED, spec="FP", complete=False, **kwargs):
    states = [SupplyPlanState(ship=f"F-{n}", market=m, good=g, units=10) for n, (m, g) in enumerate(feeds)]
    operations = {s.actor_id: {"id": s.actor_id, "kind": "supply_market", "labels": [f"startup:feed:{s.good}"]}
                  for s in states}
    obs = observation(spec, gate_needs=needs, chain=CHAIN, chain_makers=MAKERS, gate_complete=complete, **kwargs)
    obs.running, obs.operations = [*views(*states), *obs.running], operations
    return obs


def decided(obs, **run_fields):
    run = progress(Phase.GATE)
    run.plan = plan()
    for name, value in run_fields.items():
        setattr(run, name, value)
    return wind_down(obs, run, config(), Phase.GATE)


def stopped(obs) -> set[tuple[str, str]]:
    by_id = {r.actor_id: (r.market, r.good) for r in obs.of_kind("supply_plan")}
    orders = [a.command for a in decided(obs) if isinstance(a.command, UpdateOperation)]
    assert all(o.params == {"wind_down": True} for o in orders)
    return {by_id[o.operation_id] for o in orders}


def test_only_the_delivered_materials_own_feeds_stop_and_a_shared_input_goes_on_to_the_other_maker():
    assert stopped(look({"FAB": 50})) == set(EXCLUSIVE)
    assert stopped(look({"FAB": 50, "ADV": 1})) == set()
    assert stopped(look({}, complete=True)) == set(EXCLUSIVE + SHARED)


def test_a_pending_feed_is_dropped_only_if_nothing_unfinished_needs_its_good():
    obs = look({"FAB": 50}, feeds=[])
    obs.operations = {i: {"id": i, "kind": "supply_market", "status": "starting", "labels": [f"startup:feed:{good}"]}
                      for i, good in (("a", "SILICON"), ("b", "COPPER_ORE"))}
    assert [a.command for a in decided(obs)] == [StopOperation(operation_id="a")]


def test_the_delivered_materials_kept_goods_are_sold_again():
    assert wanted_goods(plan(), CHAIN, {"FAB": 50}) == ["COPPER_ORE", "IRON_ORE"]
    site = SiteSpec(waypoint="X1-TEST-AST", mode="MINE", extractors=["A-3"], prefer_goods=["SILICON", "COPPER_ORE"],
                    goods={"SILICON": "keep", "COPPER_ORE": "keep"})
    obs = look({"FAB": 50}, feeds=[], running=[ExtractionState(sites=[site])])
    [action] = decided(obs)
    order = action.command
    assert isinstance(order, SetExtractionSale) and order.goods == {"SILICON": None}
    assert order.prefer_goods == ["COPPER_ORE"]


def test_spare_feeders_go_to_the_trade_pool_once_their_chain_is_done():
    ships = [f"A-{n}" for n in range(3, 9)]
    obs = look({"FAB": 50}, feeds=[], spec="FP" + "H" * 7, running=[pool("A-9")])
    obs.feeders = set(ships)
    released = [a for a in decided(obs, feeders=ships) if isinstance(a.command, AddMembers)]
    assert [a.returned for a in released] == ships[:3]  # three feeds are left of FAB's chain
    done = look({}, feeds=[], spec="FP" + "H" * 7, complete=True, running=[pool("A-9")])
    assert [a.returned for a in decided(done, feeders=ships)] == ships


def test_a_material_nearly_done_is_fed_no_more_while_a_dear_rest_is():
    priced = plan()
    for material in priced.materials:
        material.resting = 3_000
    feeds = [f for f in EXCLUSIVE + SHARED]
    obs = look({"FAB": 500, "ADV": 24}, feeds=feeds)  # 1.5M of FAB, 72,000 of ADV
    orders = [a.command for a in decided(obs, plan=priced) if isinstance(a.command, UpdateOperation)]
    by_id = {r.actor_id: (r.market, r.good) for r in obs.of_kind("supply_plan")}
    assert {by_id[o.operation_id] for o in orders} == set(EXCLUSIVE)
