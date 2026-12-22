"""The gate's supply brake: buying a material waits while its maker's supply is low, unless the gate is behind."""
from datetime import timedelta

from support.startup import GATE
from support.startup_obs import NOW, observation, progress

from scripts.startup import Phase, StartupConfig
from scripts.startup.gate_caps import caps, full_cap, paused
from scripts.startup.phases.trickle import tune
from scripts.startup.plan import Maker, build_plan, due, rate
from scripts.startup.plan.model import GatePlan

CFG = StartupConfig()


def _plan() -> GatePlan:
    return build_plan(NOW, GATE, {"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 10}, None, {}, {})


def _obs(supply: str | None, later: float = 0.0, needs=None):
    makers = {g: [Maker(market="M1", supply=supply)] for g in ("FAB_MATS", "ADVANCED_CIRCUITRY")}
    needs = needs or {"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 10}
    return observation(now=NOW + timedelta(hours=later), gate_needs=needs,
                       gate_goods=["FAB_MATS", "ADVANCED_CIRCUITRY"], makers=makers,
                       resting={"FAB_MATS": 1000, "ADVANCED_CIRCUITRY": 5000})


def _prog():
    p = progress(Phase.FLEET)
    p.plan = _plan()
    return p


def test_buying_pauses_at_limited_and_resumes_at_moderate():
    assert set(paused(_obs("LIMITED"), _prog(), CFG)) == {"FAB_MATS", "ADVANCED_CIRCUITRY"}
    assert set(paused(_obs("SCARCE"), _prog(), CFG)) == {"FAB_MATS", "ADVANCED_CIRCUITRY"}
    for fine in ("MODERATE", "HIGH", None):  # None: supply not seen, so no brake
        assert paused(_obs(fine), _prog(), CFG) == {}
    obs = _obs("LIMITED")
    pause = paused(obs, _prog(), CFG)
    assert set(caps(CFG, obs.resting, obs.gate_goods, 0, pause).values()) == {0}
    assert caps(CFG, obs.resting, obs.gate_goods, 0)["FAB_MATS"] == 1150


def test_a_gate_behind_its_24_hour_schedule_is_bought_at_the_cap_whatever_the_supply():
    assert due(_plan().materials[0], _plan(), NOW + timedelta(hours=12), 24.0) == 69  # x^1.7: 31% by half time
    # 12 h in: 69 FAB_MATS may still be missing (+10 slack), 7 circuits (+1)
    needs = {"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 8}  # nothing of the one bought, a fifth of the other
    assert set(paused(_obs("SCARCE", later=12, needs=needs), _prog(), CFG)) == {"ADVANCED_CIRCUITRY"}
    assert set(paused(_obs("SCARCE", later=1), _prog(), CFG)) == {"FAB_MATS", "ADVANCED_CIRCUITRY"}  # 1 h in: fine


def test_behind_lifts_the_brake_only_for_the_material_that_is_behind():
    obs = _obs("SCARCE", later=12, needs={"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 4})
    assert set(paused(obs, _prog(), CFG)) == {"ADVANCED_CIRCUITRY"}  # 100 > 69+10: behind; 4 <= 8: on schedule
    assert full_cap(CFG, obs.resting, obs.gate_goods, paused(obs, _prog(), CFG))["ADVANCED_CIRCUITRY"] == 0


def test_the_rate_is_what_is_left_over_the_hours_left():
    assert rate(100, _plan(), NOW, 24.0) == 100 / 24 and rate(50, _plan(), NOW + timedelta(hours=12), 24.0) == 50 / 12
    assert rate(10, _plan(), NOW + timedelta(hours=30), 24.0) == 10


def test_tune_sets_the_paused_caps_to_zero_on_the_running_gate():
    from actors.build_gate import BuildGateState
    gate = BuildGateState(system="X1-TEST", gate=GATE, borrow=1, max_unit_price={"FAB_MATS": 1150,
                          "ADVANCED_CIRCUITRY": 5750}, credit_reserve=100_000)
    obs = _obs("LIMITED")
    obs.running = [gate]
    cfg = StartupConfig(gate_stages=())
    actions = tune(obs, _prog(), cfg, Phase.FLEET)
    assert actions and actions[0].command.params["max_unit_price"] == {"FAB_MATS": 0, "ADVANCED_CIRCUITRY": 0}
    assert "paused" in actions[0].text


def test_idle_credits_lift_the_brake_with_the_higher_cap_on_the_material_furthest_behind():
    from scripts.startup.gate_caps import surplus_multiples
    obs = _obs("SCARCE")
    obs.credits = CFG.gate_surplus
    assert paused(obs, _prog(), CFG) == {}
    at = surplus_multiples(obs, CFG)
    assert at == {"FAB_MATS": 3.0, "ADVANCED_CIRCUITRY": 1.75}
    assert caps(CFG, obs.resting, obs.gate_goods, 0, multiples=at) == {"FAB_MATS": 3000, "ADVANCED_CIRCUITRY": 8750}
    obs.credits = CFG.gate_surplus - 1
    assert surplus_multiples(obs, CFG) is None and paused(obs, _prog(), CFG)


def test_idle_credits_add_two_traders():
    from scripts.startup.phases.refill import pool_target
    obs, run = observation("FPHHHHH", credits=CFG.gate_surplus), progress(Phase.GATE)
    assert pool_target(obs, run, CFG) == CFG.trade_ships + 2
    obs.credits -= 1
    assert pool_target(obs, run, CFG) == CFG.trade_ships


def test_with_idle_credits_the_running_gate_may_borrow_more_buyers():
    from actors.build_gate import BuildGateState
    obs, run = _obs("HIGH"), _prog()
    obs.credits = CFG.gate_surplus
    obs.running = [BuildGateState(system=obs.system, gate=GATE, borrow=CFG.gate_buyers)]
    [action] = tune(obs, run, CFG, Phase.GATE)
    assert action.command.params["borrow"] == CFG.gate_surplus_buyers
