"""A jump trip from the cached ship: JumpTo takes it too, so the ship is not read at all."""
import pytest
from support.jump import A1, G1, M1, two_systems

from actors.travel import TravelState
from harness.crash import assert_crash_safe, make_api, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

READ = "GET /my/ships/SHIP-1"


def at(waypoint: str):
    server = two_systems()
    server.ships["SHIP-1"].location = waypoint
    return server


async def seen(waypoint: str):
    return await make_api(at(waypoint).transport()).fleet.get_ship("SHIP-1")


def warmed(ship):
    def cache(store: StateStore) -> SqlFetchCache:
        cached = SqlFetchCache(store.engine)
        if cached.reader.ship("SHIP-1") is None:
            cached.note_ship(ship, two_systems().clock.now())
        return cached
    return cache


def trip() -> TravelState:
    return TravelState(ship="SHIP-1", dest=M1, allow_jump=True)


@pytest.mark.parametrize("start", [A1, G1])  # G1: already at the gate it jumps from
async def test_a_jump_trip_from_the_cached_ship_reads_no_ship(start):
    server = at(start)
    final, _ = await run_actor(server, StateStore.in_memory(), trip(), cache=warmed(await seen(start)))
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count(READ) == 0 and server.ships["SHIP-1"].location == M1


async def test_a_jump_trip_from_the_cached_ship_is_crash_safe():
    ship = await seen(G1)
    report = await assert_crash_safe(lambda: at(G1), trip, cache=warmed(ship))
    assert report.scenarios == report.expected_scenarios
