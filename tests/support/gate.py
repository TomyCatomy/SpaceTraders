"""Shared helpers of the construction and gate tests: a system with a gate being built and its sellers."""
from actors.build_gate import BuildGateState
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from support.trade import seed

A1, F53, D44, GATE = "X1-TEST-A1", "X1-TEST-F53", "X1-TEST-D44", "X1-TEST-I59"
SITE = f"/systems/X1-TEST/waypoints/{GATE}/construction"
SUPPLY = f"POST {SITE}/supply"


def gate_world(fab: tuple[int, int] = (60, 20), circuits: tuple[int, int] = (10, 4), credits: int = 100_000,
               circuit_step: int = 0, circuit_drift: int = 0, ships: int = 1) -> FakeServer:
    """A1 (0, 0) start; F53 (20, 0) exports FAB_MATS at 100 (10 per transaction); D44 (0, 20) exports
    ADVANCED_CIRCUITRY at 500 (3 per transaction, +`circuit_step` per purchase); the gate I59 (20, 20) still needs
    `fab` and `circuits` (required, fulfilled). Every waypoint sells fuel. SHIP-1.. (40-unit holds) docked at A1."""
    server = FakeServer(credits=credits)
    for symbol, x, y in [(A1, 0, 0), (F53, 20, 0), (D44, 0, 20)]:
        server.add_waypoint(symbol, x, y)
    server.add_gate(GATE, 20, 20, [], materials={"FAB_MATS": fab, "ADVANCED_CIRCUITRY": circuits})
    server.add_good(F53, "FAB_MATS", "EXPORT", price=100, volume=10)
    server.add_good(D44, "ADVANCED_CIRCUITRY", "EXPORT", price=500, volume=3, price_step=circuit_step,
                    drift=circuit_drift)
    for n in range(1, ships + 1):
        server.add_ship(f"SHIP-{n}", A1)
    return server


def priced_cache(store: StateStore) -> SqlFetchCache:
    """The gate world's prices known, as scouts would have read them (once per database)."""
    return seed(SqlFetchCache(store.engine), gate_world())


def build(**kwargs) -> BuildGateState:
    kwargs.setdefault("ship", "SHIP-1")
    kwargs.setdefault("system", "X1-TEST")
    kwargs.setdefault("credit_reserve", 10_000)
    kwargs.setdefault("borrow", 0)
    return BuildGateState(**kwargs)
