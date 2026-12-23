"""Feeding the gate's makers: the targets from the plan, and the supply_market operations the phase starts."""
from datetime import timedelta

from support.startup import GATE, config
from support.startup_obs import NOW, observation, progress, views

from actors.jobs import ShipInfo
from actors.supply_market import SupplyPlanState, supply_market_job
from models.systems.supply_chain import SupplyChain
from scripts.startup.api import BuyEntry, SlotEntry, StartOperation
from scripts.startup.config import SHUTTLE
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
    assert _shuttle(op.ships["command"][0])


def _shuttle(entry) -> bool:
    return isinstance(entry, BuyEntry) and entry.buy.type == SHUTTLE


def test_shuttles_are_bought_up_to_the_limit_one_a_tick_and_then_the_free_ones_are_used():
    from actors.extraction import ExtractionState
    obs, run = _feeding("FMMVSHHH", credits=300_000)
    obs.running, obs.mined = views(ExtractionState(sites=[])), {"IRON_ORE", "QUARTZ_SAND"}
    two = config(feed_haulers=2)
    [first] = [a for a in _orders(obs, run, two) if isinstance(a.command, StartOperation)]
    assert first.key == "feed:F52:IRON" and _shuttle(first.command.ships["command"][0])
    run.attempts[first.key] = NOW
    [second] = [a for a in _orders(obs, run, two) if isinstance(a.command, StartOperation)]
    assert second.key != first.key and second.command.params["source"] == "extract"
    assert "max_loss_per_unit" not in second.command.params
    obs.feeders = {"A-6", "A-7"}  # both bought: no third, and one that is free commands the next feed
    [free] = [a for a in _orders(obs, run, two) if isinstance(a.command, StartOperation)]
    [entry] = free.command.ships["command"]
    assert isinstance(entry, SlotEntry) and entry.ship in obs.feeders
    obs.leased = set(obs.feeders)
    assert not [a for a in _orders(obs, run, two) if isinstance(a.command, StartOperation)]
    assert "busy" in _orders(obs, run, two)[0].text


def test_buying_supplements_the_mining_of_a_raw_input():
    """Bought alone before any site yields it; mined once one does; both while the maker is still short of it."""
    def source(mined: bool, supply: str | None, sold: bool = True) -> str | None:
        obs, run = _feeding(credits=300_000)
        obs.mined = {"IRON_ORE"} if mined else set()
        obs.traders = {"IRON_ORE": {"H60": (False, supply), **({"J88": (True, "HIGH")} if sold else {})}}
        run.attempts = {key: NOW for key in ("feed:F52:IRON", "feed:F52:QUARTZ_SAND")}
        started = [a.command for a in _orders(obs, run) if a.key == "feed:H60:IRON_ORE" and a.command is not None]
        return started[0].params["source"] if started else None

    assert source(False, "SCARCE") == "buy" and source(False, "SCARCE", sold=False) is None
    assert source(True, "MODERATE") == "extract" and source(True, "SCARCE") == "auto"
    assert source(True, "SCARCE", sold=False) == "extract"


def test_the_feed_that_has_waited_longest_goes_first():
    obs, run = _feeding(credits=300_000)
    run.attempts["feed:F52:IRON"] = NOW - timedelta(seconds=config().feed_retry + 1)
    from actors.extraction import ExtractionState
    obs.running, obs.mined = views(ExtractionState(sites=[])), {"IRON_ORE", "QUARTZ_SAND"}
    [action] = [a for a in _orders(obs, run) if isinstance(a.command, StartOperation)]
    assert action.key == "feed:F52:QUARTZ_SAND"  # never tried, and nearer the gate than the never tried IRON_ORE
    run.attempts[action.key] = NOW
    [action] = [a for a in _orders(obs, run) if isinstance(a.command, StartOperation)]
    assert action.key == "feed:F52:IRON"  # equal supply: the nearer of the two waiting goes first
    run.attempts[action.key] = NOW
    [action] = [a for a in _orders(obs, run) if isinstance(a.command, StartOperation)]
    assert action.key == "feed:H60:IRON_ORE"


def test_a_feed_ship_the_supply_job_accepts():
    """A probe was once sent: the job declines a ship without a hold, so nothing was ever fed."""
    params = {"market": "F52", "good": "IRON", "units": 5}

    def ship(hold: int) -> ShipInfo:
        return ShipInfo(symbol="A-9", role="HAULER", frame="FRAME_SHUTTLE", system="X1-TEST", waypoint="F52",
                        nav_status="DOCKED", cargo_capacity=hold, fuel_capacity=300)

    assert supply_market_job(ship(40), params) and supply_market_job(ship(0), params) is None


def test_a_feeder_is_no_hauler_until_the_gate_is_complete():
    obs, _ = _feeding("FPHH")
    obs.feeders = {"A-3"}
    assert obs.classes()["feeder"] == ["A-3"] and "A-3" not in obs.classes()["hauler"]


def test_a_feed_is_not_restarted_while_it_runs_or_within_the_retry_and_not_before_the_extraction_phase():
    obs, run = _feeding()
    obs.running = views(SupplyPlanState(ship="A-2", market="F52", good="IRON", units=5))
    assert not [a for a in _orders(obs, run) if a.key == "feed:F52:IRON"]
    obs, run = _feeding()
    run.attempts["feed:F52:IRON"] = NOW - timedelta(seconds=60)
    assert not [a for a in _orders(obs, run) if a.key == "feed:F52:IRON"]
    run.attempts["feed:F52:IRON"] = NOW - timedelta(seconds=config().feed_retry + 1)
    assert [a for a in _orders(obs, run) if a.key == "feed:F52:IRON"]
    obs, run = _feeding()
    assert _orders(obs, run, phase=Phase.FLEET) == []


def test_the_scarcest_input_is_fed_first_and_a_well_supplied_one_not_at_all():
    obs, run = _feeding(credits=300_000)
    obs.traders = {"IRON": {"F52": (False, "HIGH")}, "QUARTZ_SAND": {"F52": (False, "SCARCE")}}
    keys = [a.key for a in _orders(obs, run)]
    assert keys[0] == "feed:F52:QUARTZ_SAND" and "feed:F52:IRON" not in keys


def test_a_feed_waits_while_the_budget_would_refuse_its_shuttle():
    obs, run = _feeding(credits=300_000)
    obs.ship_room = lambda: 10_000
    actions = _orders(obs, run)
    assert not [a for a in actions if a.command is not None]
    assert any("budget holds it back" in a.text for a in actions if a.waiting)
