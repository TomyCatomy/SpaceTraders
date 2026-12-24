"""The expand script end to end on a FakeServer: the gate wait, the exploration, a kill and resume, a running HQ."""
import httpx
import pytest
from support.expand import TOKEN, hooks, options, world
from support.explore import A, B, C, H, gate
from support.hq import on_loop
from support.startup import FAKE_URL, InProcessHQ
from support.startup_kill import killed_when

from hq.launch import HQSettings, Wiring, launched_hq
from runtime.store import StateStore
from scripts.expand import ExpandHooks, ExpandPhase, ExpandProgress, run_expand
from scripts.expand.app import ExpandError

ALL = {H, A, B, C}


def explorations(store: StateStore) -> list:
    return [s for s in store.load() if s.kind == "explore"]


def done_well(server, store, progress: ExpandProgress) -> None:
    assert progress.phase == ExpandPhase.DONE and "explored" in progress.milestones
    assert set(progress.systems) == ALL and all(f.read for f in progress.systems.values())
    assert len(explorations(store)) == 1 and len(server.ships) == 4  # P1 and three bought: nothing twice
    assert not [d for d in progress.decisions if d.ok is False]


async def test_it_explores_every_system_behind_built_gates_and_says_what_they_are_for(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    progress = await run_expand(run, hooks(server, store))

    done_well(server, store, progress)
    assert progress.systems[C].depth == 3 and progress.systems[H].shipyards == ["SHIP_PROBE"]
    text = run.report.with_suffix(".md").read_text()
    assert "Trading inside each system" in text and "Not done" in text and f"| {C} | 3 | yes |" in text
    assert TOKEN not in text and TOKEN not in run.report.read_text()
    assert any(d.key == "start" and "expansion budget" in d.text for d in progress.decisions)


async def test_a_run_killed_twice_resumes_the_same_exploration(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await killed_when(lambda: explorations(store), run_expand, run, hooks(server, store), server)
    await killed_when(lambda: len(server.ships) >= 2, run_expand, run, hooks(server, store), server)
    progress = await run_expand(run, hooks(server, store))

    done_well(server, store, progress)
    assert progress.runs == 3


async def test_nothing_is_started_before_the_gate_is_complete(tmp_path):
    server, store = world(), StateStore.in_memory()
    site = server.waypoints[gate(H)]
    site.materials = {"FAB_MATS": (10, 0)}
    run = options(tmp_path)

    def waited() -> bool:
        return run.report.exists() and "wait: the gate" in run.report.read_text()
    await killed_when(waited, run_expand, run, hooks(server, store), server)

    assert not explorations(store) and len(server.ships) == 1
    assert ExpandProgress.model_validate_json(run.report.read_text()).phase == ExpandPhase.WAIT_GATE


async def test_it_drives_an_hq_that_is_already_running(tmp_path):
    server, store = world(), StateStore.in_memory()
    settings = HQSettings(port=0, agent_token=TOKEN, game_url=FAKE_URL,
                          initial_policy={"rules": [], "rescan_seconds": 600})
    async with launched_hq(settings, Wiring(server.transport(), server.clock, store, False)) as served:
        run = options(tmp_path)
        run.hq_url, run.db, run.token_file = served.url, None, None
        hook = hooks(server, store)
        hook.client_transport = InProcessHQ(served.app)
        progress = await run_expand(run, hook)
    done_well(server, store, progress)


async def test_a_report_of_another_agent_and_a_start_without_a_token_are_refused(tmp_path):
    run = options(tmp_path)
    run.report.write_text(ExpandProgress(agent="OTHER").model_dump_json())
    with pytest.raises(ExpandError, match="OTHER"):
        await run_expand(run, hooks(world(), StateStore.in_memory()))
    run.token_file = None
    with pytest.raises(ExpandError, match="--token-file"):
        await run_expand(run, ExpandHooks())


async def test_an_exploration_started_by_hand_is_adopted(tmp_path):
    server, store = world(), StateStore.in_memory()
    hook = hooks(server, store)

    async def by_hand(url: str) -> None:
        with on_loop():
            async with httpx.AsyncClient(base_url=url, timeout=60) as http:
                body = {"kind": "explore", "ships": {"probe": ["P1"]}, "labels": ["expand"],
                        "params": {"max_systems": 2, "max_depth": 1000}}
                started = await http.post("/operations", json=body)
                assert started.status_code == 201, started.text

    hook.hq_serving = by_hand
    with on_loop():
        progress = await run_expand(options(tmp_path), hook)

    assert len(explorations(store)) == 1 and progress.operation_id == explorations(store)[0].actor_id
    assert progress.phase == ExpandPhase.DONE and set(progress.systems) == ALL
