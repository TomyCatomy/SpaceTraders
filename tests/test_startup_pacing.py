"""The gate's deadline schedule, and what idle credits change."""
from datetime import timedelta

from support.startup import GATE
from support.startup_obs import NOW, observation, progress, views

from scripts.startup import Phase, StartupConfig
from scripts.startup.phases.trickle import tune
from scripts.startup.plan import build_plan, due, rate
from scripts.startup.plan.model import GatePlan

CFG = StartupConfig()


def _plan() -> GatePlan:
    return build_plan(NOW, GATE, {"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 10}, None, {}, {})


def test_the_schedule_is_slow_at_first():
    assert due(_plan().materials[0], _plan(), NOW + timedelta(hours=12), 24.0) == 69  # x^1.7: 31% by half time


def test_the_rate_is_what_is_left_over_the_hours_left():
    assert rate(100, _plan(), NOW, 24.0) == 100 / 24 and rate(50, _plan(), NOW + timedelta(hours=12), 24.0) == 50 / 12
    assert rate(10, _plan(), NOW + timedelta(hours=30), 24.0) == 10


def test_idle_credits_add_two_traders():
    from scripts.startup.phases.refill import pool_target
    obs, run = observation("FPHHHHH", credits=CFG.gate_surplus), progress(Phase.GATE)
    assert pool_target(obs, run, CFG) == CFG.trade_ships + 2
    obs.credits -= 1
    assert pool_target(obs, run, CFG) == CFG.trade_ships


def test_with_idle_credits_the_running_gate_may_borrow_more_buyers():
    from actors.build_gate import BuildGateState
    obs, run = observation(gate_goods=["FAB_MATS"]), progress(Phase.FLEET)
    obs.credits = CFG.gate_surplus
    obs.running = views(BuildGateState(system=obs.system, gate=GATE, borrow=CFG.gate_buyers))
    [action] = tune(obs, run, CFG, Phase.GATE)
    assert action.command.params["borrow"] == CFG.gate_surplus_buyers
