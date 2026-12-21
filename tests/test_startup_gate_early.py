"""The gate starts trickling while growth goes on, its price cap rises in stages with the credits, and it completes."""
import math

from support.startup import GATE, hooks, options, world

from runtime.store import StateStore
from scripts.startup import Phase, StartupConfig, run_startup
from scripts.startup import gate_caps as g

STAGES = ((200_000, 1.5), (400_000, 2.0))


def _cfg(**kw) -> StartupConfig:
    return StartupConfig(gate_stages=STAGES, gate_trickle_premium=1.2, **kw)


def test_the_stage_never_goes_down_and_the_gate_phase_takes_the_highest():
    cfg = _cfg()
    assert [g.stage_for(cfg, c, None, Phase.FLEET) for c in (0, 200_000, 400_000)] == [0, 1, 2]
    assert g.stage_for(cfg, 50_000, 1, Phase.FLEET) == 1  # the credits fell: the stage stays
    assert g.stage_for(cfg, 50_000, None, Phase.GATE) == 2
    assert [g.multiple(cfg, n) for n in range(3)] == [1.2, 1.5, 2.0]


def test_the_cap_is_the_stage_multiple_of_the_resting_price_and_zero_without_one():
    cfg = _cfg()
    assert g.caps(cfg, {"FAB_MATS": 1_391}, ["FAB_MATS", "X"], 1) == {"FAB_MATS": math.ceil(1.5 * 1_391), "X": 0}
    assert g.full_cap(cfg, {"FAB_MATS": 1_391}, ["FAB_MATS", "X"]) == {"FAB_MATS": 2_782}  # X: BuildGate's own rule
    assert g.full_cap(_cfg(gate_max_unit_price=2_000), {"FAB_MATS": 1_391}, ["FAB_MATS"]) == 2_000


def test_the_allowance_is_a_share_of_the_net_per_hour_above_the_reserve():
    class Obs:
        credits = 300_000
    cfg = _cfg(gate_trickle_share=0.25, gate_trickle_window=1800.0, gate_reserve=100_000)
    assert g.reserve(cfg, Obs(), 80_000.0) == 300_000 - 10_000  # 25 % of 80,000/h for half an hour
    assert g.reserve(cfg, Obs(), None) == 300_000 and g.reserve(cfg, Obs(), 1e9) == 100_000


async def test_the_gate_trickles_before_the_gate_phase_with_a_cap_that_rises_and_completes(tmp_path):
    server, store = world(), StateStore.in_memory()
    server.waypoints[GATE].materials = {"FAB_MATS": (200, 0), "ADVANCED_CIRCUITRY": (5, 0)}
    run = options(tmp_path, target_credits=700_000, gate_trickle=True, gate_stages=STAGES, gate_trickle_premium=1.2,
                  gate_trickle_window=600.0, min_rate_span=60.0)
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (200, 200), "ADVANCED_CIRCUITRY": (5, 5)}
    started = [d for d in progress.decisions if d.key == "gate" and d.ok and "trickle" in d.text]
    assert started and started[0].phase in (Phase.FLEET, Phase.EXTRACTION)  # before GATE, with a stage 0 cap
    stages = [d for d in progress.decisions if d.key == "gate:tune" and d.ok and "gate stage" in d.text]
    numbers = [int(d.text.split("gate stage ")[1].split()[0]) for d in stages]
    assert numbers == sorted(numbers) and numbers[-1] == len(STAGES) and len(set(numbers)) >= 2
    assert "'FAB_MATS': 60" in started[0].text  # stage 0: 1.2 x the resting 50
    assert ["'FAB_MATS': 75" in d.text for d in stages][0] and "'FAB_MATS': 100" in stages[-1].text  # x1.5, x2.0
    assert {f"gate_stage:{n}" for n in set(numbers)} <= set(progress.milestones)
    assert len([s for s in store.load() if s.kind == "build_gate"]) == 1  # one gate, trickling then bursting
