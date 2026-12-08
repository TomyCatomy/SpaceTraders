"""The startup script end to end on a small FakeServer world: register, contracts, probes, the extraction fleet and
operation, the gate, the target; and resuming after the process is killed."""
import os

from support.startup import AGENT, GATE, hooks, options, world

from runtime.state import Status
from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.progress import load_progress

ORDER = ["BOOT", "PROBES", "FLEET", "EXTRACTION", "extraction_started", "GATE", "gate_complete", "EARN",
         "target_reached", "DONE"]


def _types(server) -> dict[str, int]:
    out: dict[str, int] = {}
    for ship in server.ships.values():
        key = ship.frame if not ship.mounts else ship.mounts[0]
        out[key] = out.get(key, 0) + 1
    return out


async def test_a_new_agent_runs_to_a_complete_gate_and_the_target(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and server.credits >= 300_000
    assert sorted(progress.milestones, key=progress.milestones.get) == ORDER
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert _types(server) == {"FRAME_FRIGATE": 1, "FRAME_PROBE": 3, "MOUNT_MINING_LASER_I": 2,
                              "MOUNT_SURVEYOR_I": 1, "MOUNT_GAS_SIPHON_I": 1, "FRAME_SHUTTLE": 5}
    assert [s.kind for s in store.load() if s.kind in ("extraction", "build_gate")] == ["extraction", "build_gate"]
    assert server.registered == [AGENT] and server.account_tokens == ["account-token"]
    token = run.token_file.read_text().strip()
    assert token == f"token-{AGENT}" and os.stat(run.token_file).st_mode & 0o777 == 0o600
    assert token not in run.report.read_text() and token not in run.report.with_suffix(".md").read_text()
    assert load_progress(run.report).phase is Phase.DONE and not [d for d in progress.decisions if d.ok is False]


async def test_a_killed_run_resumes_from_its_database_and_report(tmp_path):
    ...
