"""Feeding the gate's makers: the targets from the plan, and the supply_market operations the phase starts."""
from datetime import timedelta

from support.startup import GATE, config
from support.startup_obs import NOW, observation, progress

from actors.supply_market import SupplyPlanState
from models.systems.supply_chain import SupplyChain
from runtime.control import BuyEntry, SlotEntry, StartOperation
from scripts.startup.phases import decide
from scripts.startup.plan import BUY, EXTRACT, Maker, build_plan, feed_targets, feed_units
from scripts.startup.progress import Phase

CHAIN = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON", "QUARTZ_SAND"], "IRON": ["IRON_ORE"]})
MAKERS = {"FAB_MATS": [Maker(market="F52", supply="HIGH")], "IRON": [Maker(market="H60", supply="HIGH")]}


def _plan():
    return build_plan(NOW, GATE, {"FAB_MATS": 100}, CHAIN, MAKERS, {})


def test_targets_are_each_input_at_the_maker_and_the_raw_goods_of_a_bought_input_at_its_maker():
    got = [(f.market, f.good, f.source) for f in feed_targets(_plan(), CHAIN)]
    assert got == [("F52", "IRON", BUY), ("H60", "IRON_ORE", EXTRACT), ("F52", "QUARTZ_SAND", EXTRACT)]
    unknown = build_plan(NOW, GATE, {"FAB_MATS": 100}, CHAIN, {}, {})
    assert feed_targets(unknown, CHAIN) == []


def test_a_window_of_units_is_the_schedule_rate_capped():
    target = feed_targets(_plan(), CHAIN)[0]
    assert feed_units(target, 100, _plan(), NOW, 24.0, 3600.0, 40) == 5  # 100 over 24 h, rounded up
    assert feed_units(target, 100, _plan(), NOW, 24.0, 3600.0 * 24, 40) == 40  # the cap: never a burst
    assert feed_units(target, 1, _plan(), NOW, 24.0, 60.0, 40) == 1


def _feeding(spec="FPPMMVSHHH", **kwargs):
    run = progress(Phase.GATE)
    run.plan = _plan()
    return observation(spec, gate_needs={"FAB_MATS": 100}, chain=CHAIN, **kwargs), run


def _orders(obs, run, cfg=None, phase=Phase.GATE):
    return [a for a in decide(phase, obs, run, cfg or config()) if a.key.startswith("feed:")]


def test_bought_inputs_start_capped_and_extracted_ones_wait_for_an_extraction():
    obs, run = _feeding()
    actions = _orders(obs, run)
    started = [a for a in actions if isinstance(a.command, StartOperation)]
    waiting = {a.key for a in actions if a.waiting}
    assert [a.key for a in started] == ["feed:F52:IRON"] and "feed:H60:IRON_ORE" in waiting
    op = started[0].command
    assert op.kind == "supply_market" and "startup:feed:IRON" in op.labels
    assert op.params["max_loss_per_unit"] == config().feed_loss_per_unit and op.params["source"] == "buy"
    assert isinstance(op.ships["command"][0], SlotEntry)  # a free probe holds it


def test_a_new_probe_is_bought_when_none_is_free_and_the_extraction_is_fed_once_it_runs():
    from actors.extraction import ExtractionState
    obs, run = _feeding("FMMVSHHH", credits=300_000)
    obs.running = [ExtractionState(sites=[])]
    started = {}
    for _ in range(3):  # one a tick: two would both try to buy a probe at once
        [action] = [a for a in _orders(obs, run) if isinstance(a.command, StartOperation)]
        started[action.key], run.attempts[action.key] = action.command, NOW
    assert set(started) == {"feed:F52:IRON", "feed:H60:IRON_ORE", "feed:F52:QUARTZ_SAND"}
    assert isinstance(started["feed:F52:IRON"].ships["command"][0], BuyEntry)
    assert started["feed:F52:QUARTZ_SAND"].params["source"] == "extract" and "max_loss_per_unit" not in (
        started["feed:F52:QUARTZ_SAND"].params)


def test_a_feed_is_not_restarted_while_it_runs_or_within_the_retry_and_not_before_the_extraction_phase():
    obs, run = _feeding()
    obs.running = [SupplyPlanState(ship="A-2", market="F52", good="IRON", units=5)]
    assert not [a for a in _orders(obs, run) if a.key == "feed:F52:IRON"]
    obs, run = _feeding()
    run.attempts["feed:F52:IRON"] = NOW - timedelta(seconds=60)
    assert not [a for a in _orders(obs, run) if a.key == "feed:F52:IRON"]
    run.attempts["feed:F52:IRON"] = NOW - timedelta(seconds=config().feed_retry + 1)
    assert [a for a in _orders(obs, run) if a.key == "feed:F52:IRON"]
    obs, run = _feeding()
    assert _orders(obs, run, phase=Phase.FLEET) == []
