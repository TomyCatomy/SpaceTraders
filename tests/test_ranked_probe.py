"""A lasting probe while the market reads are ranked: it goes to and reads its queue, sleeps with an empty one."""
from datetime import timedelta

import pytest
from support.ranking import MARKETS, Watched, ranked_world, reads, run_ranked

from actors.scout import ScoutProbe, ScoutProbeState
from actors.scout.probe_state import ProbePhase, QueuedRead
from actors.scout.ranked import plan, post
from harness.crash import Crash, run_actor, stored_claims
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

M = MARKETS


def lasting(**kwargs) -> ScoutProbeState:
    return ScoutProbeState(ship="P1", system="X1-TEST", markets=M, **kwargs)


def test_the_market_under_way_stays_first_and_what_was_read_stays_gone():
    state = lasting(queue=reads(M[0], M[1]), current=M[0])
    plan(state, [M[0], M[1]], reads(M[2], M[0], M[1]), {M[2]})
    assert state.queued_markets() == [M[0], M[2], M[1]] and state.shipyards == [M[2]]
    state.queue = reads(M[1])  # read M[0] while the ranking worked
    plan(state, [M[0], M[1]], reads(M[0], M[2], M[1]), set())
    assert state.queued_markets() == [M[2], M[1]]


def test_a_station_leaves_only_the_market_under_way_until_the_station_is_due():
    state = lasting(queue=reads(M[0], M[1]), current=M[0], phase=ProbePhase.ARRIVED)
    post(state, M[2], set())
    assert (state.station, state.queued_markets()) == (M[2], [M[0]])
    post(state, None, set())
    assert (state.station, state.queued_markets()) == (None, [M[0]])


def test_a_state_stored_with_one_queued_read_loads_as_a_queue():
    stored = lasting().model_dump(mode="json")
    del stored["queue"]
    assert ScoutProbeState.model_validate({**stored, "queued": M[1]}).queued_markets() == [M[1]]
    assert ScoutProbeState.model_validate({**stored, "queued": None}).queue == []


async def test_probe_without_a_queued_read_sleeps_and_requests_no_market():
    server = ranked_world()
    final = await run_ranked(server, lasting(), steps=3)
    assert final.status is Status.RUNNING and final.parked() and final.reads == 0
    assert not [c for c in server.calls if c.endswith("/market")]


async def test_probe_goes_through_its_queue_in_order_then_sleeps():
    server = ranked_world()
    final = await run_ranked(server, lasting(queue=reads(M[2], M[1])))
    assert final.reads == 2 and not final.queue and final.last_market == M[1] and final.position == M[1]
    assert [c.split("/")[-2] for c in server.calls if c.endswith("/market")] == [M[2], M[1]]


async def test_a_read_that_failed_is_not_given_again_at_once():
    server = ranked_world()
    server.waypoints[M[1]].marketplace = False  # reads answer 4001 (permanent)
    final = await run_ranked(server, lasting(queue=reads(M[1])))
    assert (final.queue, final.avoid) == ([], M[1]) and final.avoid_until > server.clock.now()
    plan(final, [], reads(M[1]), set())
    assert not final.queue


async def test_a_market_read_by_someone_else_since_it_was_queued_is_not_read_again():
    server, store = ranked_world(), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    await run_actor(server, StateStore.in_memory(), lasting(max_rounds=1), cache=lambda _: cache)  # all read once
    before = len([c for c in server.calls if c.endswith("/market")])
    old = QueuedRead(market=M[1], since=server.clock.now() - timedelta(hours=1))
    final = await run_ranked(server, lasting(queue=[old]), cache=cache)
    assert (final.queue, final.reads) == ([], 0)
    assert len([c for c in server.calls if c.endswith("/market")]) == before


async def test_an_unranked_run_ignores_the_queue():
    server = ranked_world()
    final, _ = await run_actor(server, StateStore.in_memory(), lasting(queue=reads(M[2]), max_rounds=1))
    assert final.status is Status.DONE and final.reads == len(M) and ScoutProbe.State is ScoutProbeState


async def test_ranked_reading_is_crash_safe():
    """Crash at every request of a queue of two, both ways; the resumed probe finishes it, each once."""
    queue = reads(M[2], M[1])
    reference = ranked_world()
    count = Watched(reference)
    await run_ranked(reference, lasting(queue=queue), transport=count)
    assert count.count >= 4
    for mode in ("before", "after"):
        for crash_at in range(count.count):
            server, store, state = ranked_world(), StateStore.in_memory(), lasting(queue=queue)
            with pytest.raises(Crash):
                await run_ranked(server, state, store, transport=Watched(server, crash_at, mode))
            assert store.leases() == stored_claims(store)
            final = await run_ranked(server, store=store, actor_id=state.actor_id)
            assert (final.queue, final.position, final.last_market) == ([], M[1], M[1]), f"{mode} {crash_at}"
            assert server.snapshot() == reference.snapshot(), f"{mode} {crash_at}"
            assert len(store.load()) == 1
