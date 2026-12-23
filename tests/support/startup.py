"""Shared helpers of the startup script tests: a small home system with everything a startup needs."""
from datetime import timedelta
from pathlib import Path

import httpx

import runtime.control
from harness.fake_server import FakeServer
from runtime.store import StateStore
from scripts.startup import RunHooks, StartupConfig, StartupOptions
from support.hq import on_loop
from support.idle import next_event_or_idle
from support.sse import streamed

AGENT = "STARTER"
A1, M1, Y1, Y2 = "X1-TEST-A1", "X1-TEST-M1", "X1-TEST-Y1", "X1-TEST-Y2"
AST, GAS, GATE = "X1-TEST-AST", "X1-TEST-GAS", "X1-TEST-I59"
FAKE_URL = "https://fake.test/v2"

PROBE_SPEC = dict(role="SATELLITE", frame="FRAME_PROBE", reactor="REACTOR_SOLAR_I", engine="ENGINE_IMPULSE_DRIVE_I",
                  speed=9, fuel_capacity=0, cargo_capacity=0, mounts=(), modules=())
SHUTTLE_SPEC = dict(role="TRANSPORT", frame="FRAME_SHUTTLE", engine="ENGINE_ION_DRIVE_I", speed=15, fuel_capacity=400,
                    cargo_capacity=40, mounts=(), modules=("MODULE_CARGO_HOLD_I",))
SURVEYOR_SPEC = dict(role="SURVEYOR", mounts=("MOUNT_SURVEYOR_I",), modules=(), cargo_capacity=0)
SIPHON_SPEC = dict(mounts=("MOUNT_GAS_SIPHON_I",), modules=("MODULE_CARGO_HOLD_I", "MODULE_GAS_PROCESSOR_I"))
FAR_DEADLINE = timedelta(days=365)


def world(credits: int = 150_000, offers: int = 40, pay: int = 120_000, routes: bool = False,
          accepted: int = 10_000) -> FakeServer:
    """
    A1 (0, 0): headquarters, market (fuel), where contracts want COPPER (40 units; 10,000 on accepting, 120,000 on
    fulfilling). M1 (20, 0) exports COPPER at 10, FAB_MATS at 50 and ADVANCED_CIRCUITRY at 100, and buys IRON_ORE,
    COPPER_ORE and HYDROCARBON. Shipyards Y1 (10, 0): probes 20,000, light shuttles 60,000; Y2 (0, 10): mining drones
    and siphon drones 30,000, surveyors 20,000. AST (10, 10): an asteroid; GAS (20, 10): a gas giant; the gate I59
    (20, 20) still needs FAB_MATS 20 and ADVANCED_CIRCUITRY 5. The starting fleet at A1: the command frigate
    STARTER-1 (40 hold) and the probe STARTER-2. With `routes`, A1 also buys COPPER at 60 (M1 sells it at 10), so
    trading earns well over a contract paying 1; `pay` is what a contract pays on fulfilling, `accepted` on accepting.
    """
    server = FakeServer(credits=credits)
    for symbol, x, y in [(A1, 0, 0), (M1, 20, 0), (Y1, 10, 0), (Y2, 0, 10)]:
        server.add_waypoint(symbol, x, y)
    server.add_asteroid(AST, 10, 10, ["IRON_ORE", "IRON_ORE", "COPPER_ORE"])
    server.add_gas_giant(GAS, 20, 10, ["HYDROCARBON"])
    server.add_gate(GATE, 20, 20, [], materials={"FAB_MATS": (20, 0), "ADVANCED_CIRCUITRY": (5, 0)})
    for good, price, volume in [("COPPER", 10, 20), ("FAB_MATS", 50, 10), ("ADVANCED_CIRCUITRY", 100, 5)]:
        server.add_good(M1, good, "EXPORT", price=price, volume=volume)
    for good, sell in [("IRON_ORE", 30), ("COPPER_ORE", 40), ("HYDROCARBON", 20)]:
        server.add_good(M1, good, "IMPORT", price=sell + 5, volume=20, sell=sell)
    if routes:
        server.add_good(A1, "COPPER", "IMPORT", price=65, volume=20, sell=60)
    _shipyards(server)
    server.add_ship(f"{AGENT}-1", A1)
    server.add_ship(f"{AGENT}-2", A1, status="DOCKED", fuel=0, **{k: v for k, v in PROBE_SPEC.items()
                                                                   if k not in ("mounts", "modules")})
    for n in range(offers):
        server.contract(f"C{n}", ("COPPER", A1, 40), offer=True, on_accepted=accepted, on_fulfilled=pay,
                        deadline=server.clock.now() + FAR_DEADLINE,
                        deadline_to_accept=server.clock.now() + FAR_DEADLINE)
    return server


def _shipyards(server: FakeServer) -> None:
    server.add_shipyard(Y1, "SHIP_PROBE", price=20_000, **PROBE_SPEC)
    server.add_shipyard(Y1, "SHIP_LIGHT_SHUTTLE", price=60_000, **SHUTTLE_SPEC)
    server.add_shipyard(Y2, "SHIP_MINING_DRONE", price=30_000)
    server.add_shipyard(Y2, "SHIP_SIPHON_DRONE", price=30_000, **SIPHON_SPEC)
    server.add_shipyard(Y2, "SHIP_SURVEYOR", price=20_000, **SURVEYOR_SPEC)


def config(**kwargs) -> StartupConfig:
    """Thresholds for the small world: its prices, a 300,000 target."""
    prices = {"SHIP_PROBE": 20_000, "SHIP_MINING_DRONE": 30_000, "SHIP_SURVEYOR": 20_000,
              "SHIP_SIPHON_DRONE": 30_000, "SHIP_LIGHT_SHUTTLE": 60_000}
    # (gate_trickle, gate_stages: off here; tests/test_startup_gate_early.py turns them on)
    defaults = dict(target_credits=300_000, gate_start_credits=150_000, price_estimates=prices,
                    gate_trickle=False, gate_stages=(), surveyors=1, miners=2,
                    )
    return StartupConfig(**{**defaults, **kwargs})


def options(tmp: Path, **kwargs) -> StartupOptions:
    return StartupOptions(symbol=AGENT, faction="COSMIC", token_file=tmp / "tokens" / f"{AGENT}.token",
                          db=tmp / "unused.db", report=tmp / "report.json", config=config(**kwargs),
                          account_token="account-token")


def hooks(server: FakeServer, store: StateStore) -> RunHooks:
    return RunHooks(transport=server.transport(), base_url=FAKE_URL, clock=server.clock, store=store,
                    rate_limited=False, next_event=next_event_or_idle, hq_transport=InProcessHQ)


class InProcessHQ(httpx.ASGITransport):
    """The run's HQ requests answered in process, all on the event loop (`support.hq.on_loop`): over a socket, or with
    a route on a worker thread, how far the actors get under the FakeClock would depend on the machine. The endless
    `GET /events` is streamed (`support.sse`): `ASGITransport` would wait for its end."""

    async def handle_async_request(self, request):
        with on_loop():
            if request.url.path == "/events":
                return await streamed(self.app, request)
            return await super().handle_async_request(request)


def as_runtime(command):
    """The runtime's own command for one the script sends (the same JSON), to hand it to a dispatcher directly."""
    return getattr(runtime.control, type(command).__name__).model_validate(command.model_dump(exclude_unset=True))
