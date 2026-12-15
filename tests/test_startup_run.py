"""The startup script end to end on a small FakeServer world: register, contracts, probes, the extraction fleet and
operation, the gate, the target; and resuming after the process is killed."""
import asyncio
import os

import pytest
from support.startup import AGENT, GATE, hooks, options, world

from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.progress import load_progress

ORDER = ["BOOT", "PROBES", "FLEET", "EXTRACTION", "extraction_started", "GATE", "gate_complete", "EARN",
         "target_reached", "DONE"]
FLEET = {"FRAME_FRIGATE": 1, "FRAME_PROBE": 3, "MOUNT_MINING_LASER_I": 2, "MOUNT_SURVEYOR_I": 1,
         "MOUNT_GAS_SIPHON_I": 1, "FRAME_SHUTTLE": 5}


def _types(server) -> dict[str, int]:
    out: dict[str, int] = {}
    for ship in server.ships.values():
        key = ship.frame if not ship.mounts else ship.mounts[0]
        out[key] = out.get(key, 0) + 1
    return out


async def test_a_new_agent_runs_to_a_complete_gate_and_the_target(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path, target_credits=600_000)  # EARN runs a while: the trade pool starts
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and server.credits >= 600_000
    assert any(d.key == "pool" and d.ok for d in progress.decisions)
    assert sorted(progress.milestones, key=progress.milestones.get) == ORDER
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert _types(server) == FLEET
    assert sorted(s.kind for s in store.load() if s.kind in ("extraction", "build_gate")) == ["build_gate",
                                                                                         "extraction"]
    assert server.registered == [AGENT] and server.account_tokens == ["account-token"]
    token = run.token_file.read_text().strip()
    assert token == f"token-{AGENT}" and os.stat(run.token_file).st_mode & 0o777 == 0o600
    assert token not in run.report.read_text() and token not in run.report.with_suffix(".md").read_text()
    assert load_progress(run.report).phase is Phase.DONE and not [d for d in progress.decisions if d.ok is False]


async def _killed_when(condition, run, server, store) -> None:
    """Run until `condition(server, store)` holds, then kill the process (cancel everything mid-flight)."""
    task = asyncio.create_task(run_startup(run, hooks(server, store)))
    while not task.done() and not condition(server, store):
        await asyncio.sleep(0.01)
    assert not task.done(), "the run ended before the kill"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_a_run_killed_twice_resumes_from_its_database_and_report(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await _killed_when(lambda s, _: len(s.ships) >= 6, run, server, store)  # mid-FLEET: drones being bought
    await _killed_when(lambda _, st: any(x.kind == "build_gate" for x in st.load()), run, server, store)
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and progress.runs == 3 and server.registered == [AGENT]
    assert sorted(progress.milestones, key=progress.milestones.get) == ORDER
    assert _types(server) == FLEET  # nothing bought twice
    assert [s.kind for s in store.load() if s.kind == "extraction"] == ["extraction"]
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert len([s for s in store.load() if s.kind == "build_gate"]) == 1  # (it may still wind its buyers down)


KILL_POINTS = {
    "right after registering": lambda s, _: len(s.calls) >= 3,
    "after the first probes": lambda s, _: len(s.ships) >= 4,
    "once the extraction started": lambda _, st: any(x.kind == "extraction" for x in st.load()),
}


@pytest.mark.parametrize("point", KILL_POINTS)
async def test_a_run_killed_anywhere_ends_with_the_same_fleet(tmp_path, point):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await _killed_when(KILL_POINTS[point], run, server, store)
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE and progress.runs == 2 and _types(server) == FLEET
    assert server.registered == [AGENT] and len([s for s in store.load() if s.kind == "extraction"]) == 1
