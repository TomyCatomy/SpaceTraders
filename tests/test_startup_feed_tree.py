"""Feeding follows the supply chain to any depth; cycles end; a maker never feeds itself what it makes."""
from support.startup import GATE, config
from support.startup_obs import NOW, observation, progress

from models.systems.supply_chain import SupplyChain
from scripts.startup.api import StartOperation
from scripts.startup.phases import decide
from scripts.startup.plan import BUY, EXTRACT, GatePlan, Maker, build_plan, feed_targets, wanted_goods
from scripts.startup.progress import Phase

CHAIN = SupplyChain(exportToImportMap={"CIRCUITRY": ["ELECTRONICS"], "ELECTRONICS": ["COPPER"],
                                       "COPPER": ["COPPER_ORE"], "COPPER_ORE": ["EXPLOSIVES"]})


def _makers(**markets: str) -> dict:
    return {good: [Maker(market=market)] for good, market in markets.items()}


MAKERS = _makers(CIRCUITRY="A1", ELECTRONICS="B1", COPPER="C1")


def _plan(chain=CHAIN, makers=MAKERS):
    return build_plan(NOW, GATE, {"CIRCUITRY": 100}, chain, makers, {})


def _rows(targets):
    return [(t.market, t.good, t.source, t.depth) for t in targets]


def test_every_input_is_followed_down_to_the_ore():
    assert _rows(feed_targets(_plan(), CHAIN, MAKERS)) == [
        ("A1", "ELECTRONICS", BUY, 1), ("B1", "COPPER", BUY, 2), ("C1", "COPPER_ORE", EXTRACT, 3)]
    assert wanted_goods(_plan(), CHAIN) == ["COPPER_ORE"]


def test_a_cycle_ends_and_each_target_is_listed_once():
    chain = SupplyChain(exportToImportMap={"CIRCUITRY": ["ELECTRONICS"], "ELECTRONICS": ["COPPER"],
                                           "COPPER": ["ELECTRONICS", "CIRCUITRY", "COPPER_ORE"]})
    assert [(t.market, t.good) for t in feed_targets(_plan(chain), chain, MAKERS)] == [
        ("A1", "ELECTRONICS"), ("B1", "COPPER"), ("C1", "ELECTRONICS"), ("C1", "COPPER_ORE")]


def test_a_good_made_where_it_is_needed_is_not_carried_there_but_its_ore_is():
    makers = _makers(CIRCUITRY="A1", ELECTRONICS="B1", COPPER="B1")
    assert _rows(feed_targets(_plan(makers=makers), CHAIN, makers)) == [
        ("A1", "ELECTRONICS", BUY, 1), ("B1", "COPPER_ORE", EXTRACT, 3)]


def test_a_stored_plan_of_one_level_loads_and_current_markets_extend_it():
    old = GatePlan.model_validate_json(_plan(makers=_makers(CIRCUITRY="A1")).model_dump_json())
    assert [t.depth for t in feed_targets(old, CHAIN, MAKERS)] == [1, 2, 3]
    assert [t.depth for t in feed_targets(old, CHAIN)] == [1]  # no maker of ELECTRONICS known: no further


def test_the_scarcest_is_fed_first_however_deep():
    run = progress(Phase.GATE)
    run.plan = _plan()
    obs = observation("FPH", credits=300_000, gate_needs={"CIRCUITRY": 100}, chain=CHAIN, chain_makers=MAKERS,
                      traders={"COPPER": {"B1": (False, "SCARCE")}, "ELECTRONICS": {"A1": (False, "LIMITED")}})
    [first] = [a.command for a in decide(Phase.GATE, obs, run, config()) if isinstance(a.command, StartOperation)
               and a.key.startswith("feed:")]
    assert (first.params["market"], first.params["good"]) == ("B1", "COPPER")
