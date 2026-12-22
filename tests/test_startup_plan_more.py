"""Replanning, the maker probes, the gate data log, the NEXT hook and the kept goods of the chosen mining site."""
from datetime import timedelta

from support.startup import GATE, config
from support.startup_obs import NOW, observation, progress

from models.systems.supply_chain import SupplyChain
from scripts.startup.buying import probes_wanted, watch_markets
from scripts.startup.choice import choose_mode
from scripts.startup.crew import extraction_crew
from scripts.startup.datalog import data_rows, keep_rows
from scripts.startup.phases import decide
from scripts.startup.plan import Maker, build_plan
from scripts.startup.policy import desired_policy
from scripts.startup.progress import Phase
from scripts.startup.sites import SiteChoice, SiteView

CHAIN = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON", "QUARTZ_SAND"], "IRON": ["IRON_ORE"]})


def _run(phase=Phase.FLEET, makers=None):
    run = progress(phase)
    run.plan = build_plan(NOW, GATE, {"FAB_MATS": 100}, CHAIN, makers or {}, {})
    return run


def test_replan_keeps_the_baseline_and_adds_what_was_found_once_per_phase():
    run, found = _run(), {"FAB_MATS": [Maker(market="F52", supply="HIGH")], "IRON": [Maker(market="H60")]}
    obs = observation(now=NOW + timedelta(hours=2), gate_needs={"FAB_MATS": 90}, chain=CHAIN, makers=found)
    action = next(a for a in decide(Phase.FLEET, obs, run, config()) if a.key == "replan")
    plan = action.plan
    assert plan.built_at == NOW and plan.materials[0].units == 100  # the baseline of the schedule stays
    assert plan.materials[0].maker.market == "F52" and plan.materials[0].inputs[0].maker.market == "H60"
    assert action.milestone == "replan:FLEET"
    run.milestones["replan:FLEET"] = NOW
    assert not [a for a in decide(Phase.FLEET, obs, run, config()) if a.key == "replan"]  # once per phase
    again = _run(makers=found)
    kept = next(a for a in decide(Phase.FLEET, observation(gate_needs={"FAB_MATS": 100}, chain=CHAIN), again,
                                  config()) if a.key == "replan")
    assert kept.plan is None and "unchanged" in kept.text  # a read showing no maker keeps the known one


def test_makers_get_a_parked_probe_each_up_to_the_maximum_and_a_rule_for_it():
    obs = observation("FPPP", watch=["X1-TEST-M9", "X1-TEST-M8", "X1-TEST-M7"])
    cfg = config()
    assert watch_markets(obs, cfg) == ["X1-TEST-M9", "X1-TEST-M8"]  # watch_max 2
    base = probes_wanted(observation("FPPP", waypoints=obs.waypoints), cfg)
    assert probes_wanted(obs, cfg) == base + 2
    ids = {r.id: r for r in desired_policy(Phase.TRADE, obs, progress(Phase.TRADE), cfg).rules}
    rule = ids["startup-watch-X1-TEST-M9"].do.start
    assert rule.kind == "station" and rule.params == {"waypoint": "X1-TEST-M9", "stay": True, "unique": True}
    yard = next(iter(obs.yards))
    assert yard not in watch_markets(observation("FPPP", watch=[yard]), cfg)  # a parked yard needs no second probe


def test_the_data_log_has_a_row_per_maker_every_interval_with_the_frozen_flag():
    run, makers = _run(Phase.GATE), {"FAB_MATS": [Maker(market="F52", supply="LIMITED", activity="WEAK", price=1500)]}
    run.frozen = True
    obs = observation(gate_needs={"FAB_MATS": 90}, makers=makers)
    rows = data_rows(obs, run, config())
    assert [(r.good, r.market, r.supply, r.price, r.remaining, r.frozen) for r in rows] == [
        ("FAB_MATS", "F52", "LIMITED", 1500, 90, True)]
    keep_rows(run, rows)
    soon = observation(now=NOW + timedelta(seconds=60), gate_needs={"FAB_MATS": 90}, makers=makers)
    assert data_rows(soon, run, config()) == []
    later = observation(now=NOW + timedelta(seconds=config().data_every), gate_needs={"FAB_MATS": 90}, makers=makers)
    assert len(data_rows(later, run, config())) == 1
    assert data_rows(obs, progress(Phase.GATE), config()) == []  # no plan, no log


def test_the_next_hook_is_off_by_default_then_reads_the_gate_and_records_what_lies_beyond_once():
    run = progress(Phase.EARN)
    done = observation(gate_complete=True)
    assert not [a for a in decide(Phase.EARN, done, run, config()) if a.key in ("next", "fetch:jump_gate")]
    cfg = config(next_hooks=True)
    assert [a for a in decide(Phase.EARN, done, run, cfg) if a.key == "fetch:jump_gate"]
    seen = observation(gate_complete=True, connections=["X1-B2-G1"], beyond={"X1-B2": ["X1-B2-Y1"]})
    action = next(a for a in decide(Phase.EARN, seen, run, cfg) if a.key == "next")
    assert run.next_stage == {"X1-B2": ["X1-B2-Y1"]} and action.milestone == "next_hooks" and "X1-B2-Y1" in action.text
    run.milestones["next_hooks"] = NOW
    assert not [a for a in decide(Phase.EARN, seen, run, cfg) if a.key == "next"]


def test_the_mining_site_for_the_plan_keeps_the_wanted_goods_and_the_choice_notes_a_frozen_market():
    mine = SiteView([SiteChoice("X1-TEST-NEAR", False, ("QUARTZ_SAND", "ICE"))], ["X1-TEST-NEAR"], ["X1-TEST-NEAR"])
    gas = SiteView([SiteChoice("X1-TEST-GAS", False)], ["X1-TEST-GAS"], ["X1-TEST-GAS"])
    obs = observation("FPMMVSHHH", surveys=1, sites={"MINE": mine, "SIPHON": gas})
    site = extraction_crew(obs, config(), inputs=["QUARTZ_SAND"]).params["sites"][0]
    assert site["goods"] == {"QUARTZ_SAND": "keep"} and site["prefer_goods"] == ["QUARTZ_SAND"]
    run = progress(Phase.TRADE)
    run.frozen = True
    assert "tainted" in choose_mode(observation(), run, config()).text
