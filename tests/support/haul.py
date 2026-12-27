"""Helpers of the haul script tests: two systems behind built gates, a freighter, and HQ answering in process."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from harness.fake_server import FakeServer
from hq.launch import HQSettings, Wiring, launched_hq
from runtime.store import StateStore
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.controller import HaulController
from scripts.common.haul.hq import HaulHq
from support.explore import gate, market, world
from support.hq import on_loop
from support.startup import FAKE_URL, InProcessHQ

H, A, FREIGHTER = "X1-H", "X1-A", "F1"
CONFIG = HaulConfig(min_profit=1_000, age_haircut=0.0, price_age=1e9)


def server() -> FakeServer:
    """IRON is exported cheap in A and imported dear in H, one jump away; F1, a freighter, waits in H."""
    found = world({H: [A], A: [H]}, credits=2_000_000, yards={})
    found.add_good(market(A), "IRON", "EXPORT", price=100, volume=100)
    found.add_good(market(H), "IRON", "IMPORT", price=420, volume=100, sell=400)
    for system in (H, A):
        found.add_ship(f"SEEN-{system}", market(system), role="SATELLITE", frame="FRAME_PROBE", fuel=0,
                       fuel_capacity=0, cargo_capacity=0)
    found.add_ship(FREIGHTER, market(H), role="HAULER", frame="FRAME_BULK_FREIGHTER", speed=30, fuel=4000,
                   fuel_capacity=4000, cargo_capacity=490)
    return found


@asynccontextmanager
async def haul_hq(found: FakeServer):
    """HQ on `found` with both systems' waypoints, gates and market prices read; (the script's client, its app)."""
    settings = HQSettings(port=0, agent_token="agent-token", game_url=FAKE_URL,
                          initial_policy={"rules": [], "rescan_seconds": 600})
    store = StateStore.in_memory()
    with on_loop():
        async with launched_hq(settings, Wiring(found.transport(), found.clock, store, False)) as served:
            hq = HaulHq(served.url, InProcessHQ(served.app))
            try:
                for system in (H, A):
                    for state in ({"kind": "fetch_waypoints", "system": system},
                                  {"kind": "fetch_jump_gate", "system": system, "waypoint": gate(system)},
                                  {"kind": "fetch_market", "system": system, "waypoint": market(system)}):
                        actor, refused = await hq.start_leg(state)
                        assert refused is None, refused
                        await finished(hq, actor)
                yield hq
            finally:
                await hq.close()


async def finished(hq: HaulHq, actor_id: str) -> None:
    for _ in range(2000):
        run = await hq.run_of(actor_id)
        if run is None or run.status != "RUNNING":
            return
        await asyncio.sleep(0.001)
    raise AssertionError(f"{actor_id} did not end")


def controller(hq: HaulHq, found: FakeServer, tmp: Path, config=None) -> HaulController:
    return HaulController(hq, tmp / "haul.json", config or (lambda: CONFIG), found.clock.now)


async def ticking(script: HaulController, until, ticks: int = 3000) -> None:
    for _ in range(ticks):
        if until():
            return
        await script.tick()
        await asyncio.sleep(0.001)
    raise AssertionError(f"never reached: {script.state.model_dump_json()}")


M, SECOND = market(H), f"{market(H)}2"


def two_buyers() -> FakeServer:
    """`server()` with a second IRON importer in H, paying 300 to the first one's 400."""
    found = server()
    found.add_waypoint(SECOND, 70, 0)
    found.add_good(SECOND, "IRON", "IMPORT", price=320, volume=100, sell=300)
    found.add_ship("SEEN-2", SECOND, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0, cargo_capacity=0)
    return found


async def sales(script) -> dict[str, int]:
    """market -> units sold there."""
    found: dict[str, int] = {}
    for e in await script.hq.ledger(kind="SELL"):
        found[e.waypoint] = found.get(e.waypoint, 0) + e.units
    return found
