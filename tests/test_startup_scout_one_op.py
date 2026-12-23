"""The startup script's scouts: every probe of a system joins ONE scout operation (they split its markets), and a run
that already has several single-probe scout operations in a system folds them into the oldest."""
import asyncio

from support.scout import GRID, add_probe, grid_coords, grid_world
from support.startup import as_runtime
from support.startup_obs import observation

from actors.automation import Rule
from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchWaypointsState
from actors.multi_ship import MultiShipState
from actors.scout import ScoutProbeState
from harness.crash import make_api, run_actor
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from scripts.startup.api import MoveMembers, StopOperation, UpdateRule
from scripts.startup.phases.scouts import consolidate_scouts
from scripts.startup.policy import scout_rule

MARKETS = sorted(grid_coords())


async def _scouting(server, rules):
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    final, _ = await run_actor(server, store, FetchWaypointsState(system=GRID, max_age=None), cache=lambda _: cache)
    assert final.status is Status.DONE
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    return Supervisor(ctx, store), DispatcherPolicy(rules=[r.model_dump() for r in rules], rescan_seconds=None)


def _probe(server, ship: str, where: str) -> None:
    add_probe(server, ship, where)
    server.ships[ship].role, server.ships[ship].frame = "SATELLITE", "FRAME_PROBE"


def _pools(supervisor) -> list[MultiShipState]:
    return [s for s in supervisor.running() if isinstance(s, MultiShipState)]


def _shares(supervisor) -> dict[str, list[str]]:
    return {p.ship: p.markets for p in supervisor.running() if isinstance(p, ScoutProbeState) and p.markets}


async def _until(condition, steps: int = 30000) -> None:
    for _ in range(steps):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("never happened")


async def test_five_probes_end_up_in_one_scout_operation_that_splits_the_markets():
    server = grid_world({})
    for n in range(1, 6):
        _probe(server, f"P{n}", f"{GRID}-G{n % 4}{n % 3}")
    supervisor, policy = await _scouting(server, [scout_rule()])
    async with supervisor:
        dispatcher = Dispatcher(supervisor, policy)
        await dispatcher.start()
        await _until(lambda: len(_pools(supervisor)) == 1 and len(_pools(supervisor)[0].ships) == 5)
        await _until(lambda: len(_shares(supervisor)) == 5
                     and sorted(m for s in _shares(supervisor).values() for m in s) == MARKETS)
        assert len(_pools(supervisor)) == 1 and sorted(len(s) for s in _shares(supervisor).values()) == [2, 2, 2, 3, 3]
        _probe(server, "P6", f"{GRID}-G00")  # a later probe joins the same operation
        dispatcher.rescan()
        await _until(lambda: len(_pools(supervisor)[0].ships) == 6)
        assert len(_pools(supervisor)) == 1


def _scout_pool(ship: str, actor_id: str) -> MultiShipState:
    template = ScoutProbeState(ship=ship, system="X1-TEST", markets=["X1-TEST-Y1"], balanced=True)
    return MultiShipState(actor_id=actor_id, template=template, ships=[ship])


def test_a_run_with_several_scout_operations_in_a_system_folds_them_into_the_oldest():
    old, young, other = _scout_pool("A-2", "old"), _scout_pool("A-3", "young"), _scout_pool("A-4", "other")
    obs = observation("FPPP", running=[young, old, other],
                      operations={"old": {"id": "old", "started_at": "2026-01-01T00:00:00"},
                                  "young": {"id": "young", "started_at": "2026-01-02T00:00:00"},
                                  "other": {"id": "other", "started_at": "2026-01-03T00:00:00"}})
    moves = [a.command for a in consolidate_scouts(obs)]
    assert moves == [MoveMembers(operation_id="young", to="old", ships=["A-3"]),
                     MoveMembers(operation_id="other", to="old", ships=["A-4"])]
    obs.running[0].ships, obs.running[2].ships = [], []  # moved: the empty ones are stopped
    assert [a.command for a in consolidate_scouts(obs)] == [StopOperation(operation_id="young"),
                                                           StopOperation(operation_id="other")]
    obs.running[2].template.system = "X1-ELSEWHERE"  # another system keeps its own operation
    assert [a.command for a in consolidate_scouts(obs)] == [StopOperation(operation_id="young")]


async def test_bare_scout_jobs_are_released_and_the_rule_gathers_them_into_one_operation():
    server = grid_world({})
    for n in range(1, 4):
        _probe(server, f"P{n}", f"{GRID}-G{n}{n % 3}")
    old = Rule.starting("scout", id="startup-scout", frames=["FRAME_PROBE"])  # the rule before scout pools
    supervisor, policy = await _scouting(server, [old])
    async with supervisor:
        dispatcher = Dispatcher(supervisor, policy)
        await dispatcher.start()
        await _until(lambda: len([s for s in supervisor.running() if s.kind == "scout_probe"]) == 3)
        assert not _pools(supervisor)
        body = scout_rule().model_dump(mode="json", exclude={"id"})
        assert (await dispatcher.execute(as_runtime(UpdateRule(rule_id="startup-scout", changes=body)))).ok
        obs = observation("FPPP", running=[s for s in supervisor.running() if s.kind == "scout_probe"])
        for action in consolidate_scouts(obs):
            assert (await dispatcher.execute(as_runtime(action.command))).ok
        await _until(lambda: len(_pools(supervisor)) == 1 and sorted(_pools(supervisor)[0].ships) == ["P1", "P2", "P3"])
        assert len(_pools(supervisor)) == 1


def test_a_finished_bare_scout_job_is_not_stopped_again():
    job = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-Y1"], balanced=True)
    assert len(consolidate_scouts(observation("F", running=[job]))) == 1
    job.status = Status.CANCELLED  # its runner is still listed for a moment
    assert consolidate_scouts(observation("F", running=[job])) == []
