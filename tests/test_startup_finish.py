"""The run ends the moment the home gate is complete: no further command, and `expand` takes the database over."""
from datetime import UTC, datetime

from support.expand import hooks as expand_hooks
from support.startup import AGENT, GATE, config, hooks, options, world
from support.startup_obs import observation, progress

from runtime.store import StateStore
from scripts.common.api.events import HqEvent
from scripts.common.waker import STEP, Waker
from scripts.expand import ExpandConfig, ExpandOptions, ExpandPhase, run_expand
from scripts.startup import Phase, run_startup
from scripts.startup.phases import decide
from scripts.startup.progress import load_progress, save_progress


def test_no_jump_gate_ends_the_gate_phase():
    obs = observation(gate=None)
    assert decide(Phase.GATE, obs, progress(Phase.GATE), config())[-1].advance is Phase.DONE


async def test_the_run_stops_when_the_gate_is_complete_and_expand_takes_its_database(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    finished = await run_startup(run, hooks(server, store))

    assert finished.phase is Phase.DONE and list(finished.milestones)[-1] == "DONE"
    done = finished.decisions[-1]
    assert done.key == "done" and GATE in done.text and finished.finished_at == done.at

    calls = len(server.calls)
    again = await run_startup(run, hooks(server, store))  # DONE already: HQ is not even started
    assert again.decisions == finished.decisions and len(server.calls) <= calls + 1  # (the reset date)

    token = run.token_file
    follow = ExpandOptions(report=tmp_path / "expand.json", db=run.db, token_file=token,
                           config=ExpandConfig(require_earning=False))
    explored = await run_expand(follow, expand_hooks(server, store))
    assert explored.agent == AGENT and explored.phase == ExpandPhase.DONE


async def test_a_resumed_run_whose_gate_is_complete_exits_without_a_command(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await run_startup(run, hooks(server, store))
    saved = load_progress(run.report)
    saved.phase, saved.finished_at = Phase.GATE, None  # killed between the last delivery and the report
    save_progress(saved, run.report)
    decisions = len(saved.decisions)

    resumed = await run_startup(run, hooks(server, store))

    assert resumed.phase is Phase.DONE and [d.key for d in resumed.decisions[decisions:]] == ["done"]


async def test_an_old_report_still_earning_resumes_and_ends_at_once(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await run_startup(run, hooks(server, store))
    old = run.report.read_text().replace('"phase": "DONE",\n  "started_at"', '"phase": "EARN",\n  "started_at"')
    assert '"EARN"' in old
    run.report.write_text(old)

    assert load_progress(run.report).phase is Phase.GATE
    assert (await run_startup(run, hooks(server, store))).phase is Phase.DONE


class _Still:
    """A runtime whose clock stands: only an urgent event wakes before the tick is due."""

    def __init__(self):
        self.clock, self.hq = self, self

    def now(self):
        return datetime(2030, 1, 1, tzinfo=UTC)

    def events(self, types):
        return None


async def test_a_step_wakes_the_controller_at_once_when_it_is_urgent():
    async def step(events, seconds):
        return HqEvent(type=STEP)

    async def urgent():
        return True

    assert await Waker(_Still(), 60.0, step, urgent)._woken()
    assert not await Waker(_Still(), 60.0, step)._woken()
