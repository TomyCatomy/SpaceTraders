"""A probe sent on an errand: it goes there at MOVEMENT priority, holds without reading, and goes on once the want
has left the board."""
from datetime import timedelta
from functools import partial

from support.scout import REFRESH, market_get, world

import harness.crash_actor
from actors.explore import ScoutLegState
from actors.explore.leg import ScoutLeg
from actors.scout import ScoutProbe, ScoutProbeState
from actors.timed_reads import Board, Want
from client.scheduler import Priority, request_priority
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

M1, M2, M3 = "X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"
HELD = timedelta(minutes=10)


class UntilBoard(Board):
    """P1 is wanted at M3 until `HELD` has passed on the current world's clock."""

    def errand(self, ship: str) -> Want | None:
        clock = self.world.clock
        by = self.world.born + HELD
        return Want(M3, by, by) if ship == "P1" and clock.now() < by else None


def arranged(monkeypatch) -> tuple[UntilBoard, "object"]:
    board = UntilBoard()

    def make() -> FakeServer:
        board.world = world()
        board.world.born = board.world.clock.now()
        return board.world

    monkeypatch.setattr(harness.crash_actor, "StepContext", partial(StepContext, errands=board))
    return board, make


def probe() -> ScoutProbeState:
    return ScoutProbeState(ship="P1", system="X1-TEST", markets=[M1, M2], refresh=REFRESH, max_rounds=1)


async def test_the_probe_holds_at_the_errand_without_reading_then_goes_on(monkeypatch):
    _, make = arranged(monkeypatch)
    server, seen = make(), []
    server.on_request = lambda call: seen.append((call, request_priority.get(), server.clock.now() - server.born))
    final, _ = await run_actor(server, StateStore.in_memory(), probe(),
                               cache=lambda store: SqlFetchCache(store.engine))
    assert final.status is Status.DONE and not final.errand
    reads = [at for c, _, at in seen if c == market_get(M3)]
    assert all(at >= HELD for at in reads)  # no read while holding: the timed one is HQ's
    (arrival,) = [(p, at) for c, p, at in seen if c == "POST /my/ships/P1/navigate"][:1]
    assert arrival[0] == Priority.MOVEMENT and arrival[1] < HELD
    after = [at for c, _, at in seen if c == market_get(M2)]
    assert after and after[0] >= HELD  # it stayed until the want was gone


async def test_a_probe_on_an_errand_is_crash_safe(monkeypatch):
    _, make = arranged(monkeypatch)
    await assert_crash_safe(make, probe, cache=lambda store: SqlFetchCache(store.engine))


def test_priority_is_raised_while_any_probe_of_the_tree_is_on_an_errand():
    leg = ScoutLegState(ship="P1", system="X1-TEST")
    assert ScoutLeg.priority_for(leg) == Priority.BACKGROUND
    leg.sub = probe()
    assert ScoutLeg.priority_for(leg) == Priority.BACKGROUND
    leg.sub.errand = True
    assert ScoutLeg.priority_for(leg) == ScoutProbe.priority_for(leg.sub) == Priority.MOVEMENT


async def test_a_probe_whose_last_round_ends_on_an_errand_is_done(monkeypatch):
    _, make = arranged(monkeypatch)
    state = ScoutProbeState(ship="P1", system="X1-TEST", markets=[M3], refresh=REFRESH, max_rounds=1)
    final, _ = await run_actor(make(), StateStore.in_memory(), state, cache=lambda store: SqlFetchCache(store.engine))
    assert final.status is Status.DONE and final.rounds == 1
