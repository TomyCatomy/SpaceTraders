"""Shared helpers of the buy_ships tests."""
from datetime import UTC, datetime

from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

T0 = datetime(2026, 1, 1, tzinfo=UTC)


SYSTEM = "X1-TEST"


A1, Y1, Y2 = "X1-TEST-A1", "X1-TEST-Y1", "X1-TEST-Y2"


MINER, HAULER, SURVEYOR = "SHIP_MINING_DRONE", "SHIP_LIGHT_HAULER", "SHIP_SURVEYOR"


HAULER_SPEC = dict(role="HAULER", frame="FRAME_LIGHT_FREIGHTER", reactor="REACTOR_CHEMICAL_I",
                   engine="ENGINE_ION_DRIVE_I", speed=15, fuel_capacity=400, cargo_capacity=80, mounts=(),
                   modules=("MODULE_CARGO_HOLD_II", "MODULE_CREW_QUARTERS_I"))


SURVEYOR_SPEC = dict(role="SURVEYOR", mounts=("MOUNT_SURVEYOR_I",), modules=(), cargo_capacity=0)


def world(credits: int = 300_000, price_step: int = 1_000) -> FakeServer:
    """
    A1 (0, 0): the command ship SHIP-1 and the probe SHIP-2 (speed 9, no tank).
    Y1 (30, 40) sells mining drones (40,000) and surveyors; Y2 (60, 0) sells light haulers (70,000) and dearer mining
    drones (45,000). Each purchase raises that type's price there by `price_step`.
    """
    server = FakeServer(credits=credits)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(Y1, 30, 40)
    server.add_waypoint(Y2, 60, 0)
    server.add_shipyard(Y1, MINER, price=40_000, price_step=price_step)
    server.add_shipyard(Y1, SURVEYOR, price=25_000, **SURVEYOR_SPEC)
    server.add_shipyard(Y2, HAULER, price=70_000, price_step=price_step, **HAULER_SPEC)
    server.add_shipyard(Y2, MINER, price=45_000, price_step=price_step)
    server.add_ship("SHIP-1", A1)
    server.add_ship("SHIP-2", A1, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0, speed=9,
                    cargo_capacity=0)
    return server


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def new_ships(server: FakeServer) -> dict[str, tuple]:
    return {s.symbol: (s.role, s.location, s.status) for s in server.ships.values() if s.symbol.startswith("TESTER")}


async def _fetch(server: FakeServer, cache: SqlFetchCache, state):
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    return final
