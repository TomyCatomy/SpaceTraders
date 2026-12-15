"""A store written by the startup controller as it was before operations step 8 (SetPolicy, StartPool, AssignJob,
`StartActor` of BuildGate, BuyShipsOrder with a pool as `then`; a snapshot in tests/support/old_startup) is resumed by
the new controller (StartOperation, AddMembers, automation rules) and reaches the same outcome."""
import pytest
from support import old_startup
from support.startup import AGENT, GATE, hooks, options, world
from support.startup_kill import (
    dispatcher_policy,
    fleet_types,
    killed_when,
    shuttles,
    trade_pools,
    write_legacy_policy,
)

from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.progress import load_progress

FLEET = {"FRAME_FRIGATE": 1, "FRAME_PROBE": 3, "MOUNT_MINING_LASER_I": 2, "MOUNT_SURVEYOR_I": 1,
         "MOUNT_GAS_SIPHON_I": 1, "FRAME_SHUTTLE": 8}


def _running(store, kind: str) -> list:
    return [s for s in store.load() if s.kind == kind and not s.finished]


KILL_POINTS = {
    "a cargo ship bought to hold, no pool yet": lambda s, st: shuttles(s) >= 1 and not trade_pools(st),
    "a pool of two cargo ships": lambda s, st: shuttles(s) >= 2 and trade_pools(st),
    "the extraction started by AssignJob": lambda _, st: bool(_running(st, "extraction")),
    "BuildGate started with StartActor": lambda _, st: bool(_running(st, "build_gate")),
    "a refill order running": lambda _, st: bool(_running(st, "extraction")) and bool(_running(st, "buy_ships")),
}


@pytest.mark.parametrize("point", KILL_POINTS)
async def test_a_run_the_old_controller_started_is_finished_by_the_new_one(tmp_path, point):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await killed_when(lambda: KILL_POINTS[point](server, store), old_startup.run_startup, run, hooks(server, store))
    saved = load_progress(run.report)
    assert saved.phase is not Phase.DONE and not (saved.milestones.keys() & {"target_reached"})
    legacy = write_legacy_policy(store)
    assert legacy and all("id" not in rule and "do" not in rule for rule in legacy)

    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and progress.runs == 2 and server.registered == [AGENT]
    assert fleet_types(server) == FLEET  # nothing bought twice, nothing missing
    assert len(trade_pools(store)) == 1 and len([s for s in store.load() if s.kind == "extraction"]) == 1
    assert len([s for s in store.load() if s.kind == "build_gate"]) == 1
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert not [d for d in progress.decisions if d.ok is False]
    assert {r["id"] for r in dispatcher_policy(store)["rules"]} <= {"r1", "r2", "r3", "r4", "r5"} | {
        r["id"] for r in dispatcher_policy(store)["rules"] if r["id"].startswith("startup-")}


async def test_the_rules_an_old_run_stored_are_kept_not_rewritten(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await killed_when(lambda: shuttles(server) >= 2 and trade_pools(store), old_startup.run_startup, run,
                      hooks(server, store))
    write_legacy_policy(store)
    stored = [r["id"] for r in dispatcher_policy(store)["rules"]]
    await killed_when(lambda: bool(_running(store, "extraction")), run_startup, run, hooks(server, store))
    kept = [r["id"] for r in dispatcher_policy(store)["rules"]]
    assert stored and set(stored) & set(kept)  # an unchanged rule keeps its old id: the resume did not churn them
