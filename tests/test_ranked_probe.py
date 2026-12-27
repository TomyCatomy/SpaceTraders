"""A lasting probe while the market reads are ranked: it reads what it is given, sleeps otherwise."""
import pytest
from support.ranking import MARKETS, Watched, ranked_world, run_ranked

from actors.scout import ScoutProbe, ScoutProbeState
from actors.scout.probe_state import ProbePhase
from actors.scout.ranked import give, idle, post
from harness.crash import Crash, run_actor, stored_claims
from runtime.state import Status
from runtime.store import StateStore

M = MARKETS


def lasting(**kwargs) -> ScoutProbeState:
    return ScoutProbeState(ship="P1", system="X1-TEST", markets=M, **kwargs)


def test_only_an_idle_ranked_probe_can_be_given_a_read():
    state = lasting()
    give(state, M[1], True)
    assert state.queued == M[1] and state.shipyards == [M[1]] and idle(state) is None
    give(state, M[2], False)
    assert state.queued == M[1]  # it holds one already
    for busy in (lasting(max_rounds=1), lasting(phase=ProbePhase.READ), lasting(errand=True), lasting(paused=True)):
        assert idle(busy) is None
    stationed = lasting()
    post(stationed, M[2], False)
    assert (stationed.station, stationed.queued) == (M[2], M[2])


async def test_probe_without_a_queued_read_sleeps_and_requests_no_market():
    server = ranked_world()
    final = await run_ranked(server, lasting(), steps=3)
    assert final.status is Status.RUNNING and final.parked() and final.reads == 0
    assert not [c for c in server.calls if c.endswith("/market")]


async def test_probe_reads_what_it_is_given_then_sleeps():
    server = ranked_world()
    final = await run_ranked(server, lasting(queued=M[2]))
    assert final.reads == 1 and final.queued is None and final.last_market == M[2] and final.position == M[2]


async def test_a_read_that_failed_is_not_given_again_at_once():
    server = ranked_world()
    server.waypoints[M[1]].marketplace = False  # reads answer 4001 (permanent)
    final = await run_ranked(server, lasting(queued=M[1]))
    assert (final.queued, final.avoid) == (None, M[1])
    give(final, M[1], False)
    assert final.queued is None


async def test_an_unranked_run_ignores_the_queue():
    server = ranked_world()
    final, _ = await run_actor(server, StateStore.in_memory(), lasting(queued=M[2], max_rounds=1))
    assert final.status is Status.DONE and final.reads == len(M) and ScoutProbe.State is ScoutProbeState


async def test_ranked_reading_is_crash_safe():
    """Crash at every request of one queued read, both ways; the resumed probe finishes it, once."""
    reference = ranked_world()
    count = Watched(reference)
    await run_ranked(reference, lasting(queued=M[2]), transport=count)
    assert count.count >= 2
    for mode in ("before", "after"):
        for crash_at in range(count.count):
            server, store, state = ranked_world(), StateStore.in_memory(), lasting(queued=M[2])
            with pytest.raises(Crash):
                await run_ranked(server, state, store, transport=Watched(server, crash_at, mode))
            assert store.leases() == stored_claims(store)
            final = await run_ranked(server, store=store, actor_id=state.actor_id)
            assert (final.queued, final.position, final.last_market) == (None, M[2], M[2]), f"{mode} {crash_at}"
            assert server.snapshot() == reference.snapshot(), f"{mode} {crash_at}"
            assert len(store.load()) == 1
