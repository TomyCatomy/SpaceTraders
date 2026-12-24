"""The gate starts trickling while growth goes on, its price cap rises with the gate's progress, and it completes."""
from support.startup import GATE, hooks, options, world
from support.startup_obs import observation, progress, views

from actors.build_gate import BuildGateState
from runtime.store import StateStore
from scripts.startup import Phase, StartupConfig, run_startup
from scripts.startup import gate_caps as g
from scripts.startup.phases.trickle import tune

BASE = {"FAB_MATS": 1_261, "ADVANCED_CIRCUITRY": 3_832}


def _obs(delivered: float):
    return observation(gate_progress=delivered, gate_needs={"FAB_MATS": 94}, gate_goods=["FAB_MATS"],
                       resting={"FAB_MATS": 900}, credits=100_000)


def test_the_cap_is_the_cubic_of_the_gates_progress_times_the_base_price():
    cfg, run = StartupConfig(), progress(Phase.FLEET)
    obs = _obs(0.953)
    obs.running = views(BuildGateState(system=obs.system, gate=GATE, base_prices=BASE))
    assert g.caps(obs, run, cfg) == {"FAB_MATS": 5_166}  # (1.5 + 3 x 0.953^3) x 1261
    assert g.caps(_obs(0.0), run, cfg) == {"FAB_MATS": 1_892}  # the base kept, no gate running any more
    assert g.caps(_obs(0.0), progress(Phase.FLEET), cfg) == {"FAB_MATS": 1_350}  # none read yet: the resting price
    assert g.caps(obs, run, StartupConfig(gate_max_unit_price=2_000)) == 2_000


def test_the_running_gates_cap_follows_the_progress_at_once():
    cfg, run = StartupConfig(), progress(Phase.FLEET)
    run.attempts["gate:tune"] = _obs(0.5).now  # the allowance was just refreshed
    obs = _obs(0.953)
    obs.running = views(BuildGateState(system=obs.system, gate=GATE, borrow=1, base_prices=BASE,
                                       max_unit_price={"FAB_MATS": 3_702}))
    [action] = tune(obs, run, cfg, Phase.FLEET)
    assert action.command.params["max_unit_price"] == {"FAB_MATS": 5_166}


def test_the_allowance_is_a_share_of_the_net_per_hour_on_top_of_what_was_spent():
    cfg = StartupConfig(gate_trickle_share=0.25, gate_trickle_window=1800.0)
    assert g.spend_cap(cfg, 5_000, 80_000.0) == 5_000 + 10_000  # 25 % of 80,000/h for half an hour
    assert g.spend_cap(cfg, 5_000, None) == 5_000


async def test_the_gate_trickles_before_the_gate_phase_with_a_cap_that_rises_and_completes(tmp_path):
    server, store = world(), StateStore.in_memory()
    server.waypoints[GATE].materials = {"FAB_MATS": (200, 0), "ADVANCED_CIRCUITRY": (5, 0)}
    run = options(tmp_path, target_credits=700_000, gate_trickle=True, gate_trickle_window=600.0, min_rate_span=60.0)
    finished = await run_startup(run, hooks(server, store))

    assert finished.phase is Phase.DONE
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (200, 200), "ADVANCED_CIRCUITRY": (5, 5)}
    started = [d for d in finished.decisions if d.key == "gate" and d.ok and "trickle" in d.text]
    assert started and started[0].phase in (Phase.FLEET, Phase.EXTRACTION)  # before GATE
    assert "'FAB_MATS': 75" in started[0].text  # nothing delivered yet: 1.5 x the base 50
    assert any(d.key == "gate:tune" and d.ok and "max_unit_price" in d.text for d in finished.decisions)
    assert finished.gate_base_prices["FAB_MATS"] == 50
    assert len([s for s in store.load() if s.kind == "build_gate"]) == 1  # one gate, trickling then bursting
