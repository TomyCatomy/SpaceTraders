"""Scouting: assigning markets to probes, and one ScoutProbe reading its markets."""
from datetime import timedelta

from support.scout import REFRESH, WAYPOINTS, market_get, world

from actors.scout import (
    ScoutProbe,
    ScoutProbeState,
    assign_markets,
)
from client.scheduler import Priority, request_priority
from harness.crash import run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore

COORDS = {"A": (0, 0), "B": (10, 0), "C": (20, 0), "D": (0, 100), "E": (5, 100)}


def test_assign_one_market_per_probe_when_there_are_enough_probes():
    positions = {"P1": "A", "P2": "D", "P3": "C"}
    assert assign_markets(positions, ["A", "D"], COORDS) == {"P1": ["A"], "P2": ["D"]}  # P3 idle


def test_assign_clusters_and_orders_them_as_tours_when_probes_are_few():
    positions = {"P1": "A", "P2": "E"}
    assert assign_markets(positions, ["C", "B", "A", "D", "E"], COORDS) == {"P1": ["A", "B", "C"], "P2": ["E", "D"]}
    assert assign_markets({"P1": "C"}, ["A", "B", "C"], COORDS) == {"P1": ["C", "B", "A"]}
    assert assign_markets({"P1": "A"}, [], COORDS) == {}


def record_times(server: FakeServer) -> list[tuple[timedelta, str]]:
    start = server.clock.now()
    log: list[tuple[timedelta, str]] = []
    server.on_request = lambda call: log.append((server.clock.now() - start, call))
    return log


async def test_parked_probe_reads_its_market_once_per_refresh_and_nothing_else():
    server = world()
    log = record_times(server)
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M1"], refresh=REFRESH, max_rounds=4)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE and final.reads == 4 and final.rounds == 4
    # The first round finds the ship (already there: no navigation), later rounds are one market read each.
    assert [c for _, c in log] == ["GET /my/ships/P1", "GET " + WAYPOINTS, *[market_get("X1-TEST-M1")] * 4]
    reads = [t for t, c in log if c.endswith("/market")]
    margin = timedelta(seconds=1)  # StepContext.wait_margin
    assert reads == [timedelta(0), REFRESH + margin, 2 * REFRESH + margin, 3 * REFRESH + margin]  # no drift
    assert final.last_market == "X1-TEST-M1" and final.last_goods_priced == 2  # FUEL and IRON_ORE, with prices


async def test_rotating_probe_visits_its_markets_in_turn_and_starts_a_round_at_most_once_per_refresh():
    server = world()
    log = record_times(server)
    rotation = ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"]
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=rotation, refresh=REFRESH, max_rounds=2)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE and final.reads == 6
    reads = [(t, c) for t, c in log if c.endswith("/market")]
    assert [c for _, c in reads] == [market_get(m) for m in rotation * 2]
    assert reads[3][0] >= REFRESH  # the first round's flights took less than REFRESH: the second waited
    assert reads[2][0] < REFRESH
    assert server.ships["P1"].location == "X1-TEST-M3" and server.ships["P1"].status == "IN_ORBIT"  # never docks


async def test_probe_requests_run_at_background_priority():
    server = world()
    priorities = []
    server.on_request = lambda call: priorities.append(request_priority.get())
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M2"], max_rounds=2)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE
    assert ScoutProbe.priority == Priority.BACKGROUND
    assert priorities and set(priorities) == {Priority.BACKGROUND}  # the trip's requests too


async def test_probe_skips_a_market_it_cannot_read_and_gives_up_after_repeated_failures():
    server = world()
    server.waypoints["X1-TEST-M2"].marketplace = False  # reads answer 4001 (permanent)
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M1", "X1-TEST-M2"], max_rounds=2)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE and final.reads == 2 and final.failures_in_row == 1
    assert "X1-TEST-M2" in final.last_problem

    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M2"])  # unbounded, but always failing
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.FAILED and "5 failures in a row" in final.last_error
