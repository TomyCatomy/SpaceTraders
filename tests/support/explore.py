"""Shared helpers of the explore tests: systems linked by gates, probes, shipyards selling probes."""
import asyncio
from contextlib import asynccontextmanager

from actors.dispatcher import Dispatcher, DispatcherPolicy
from harness.crash import make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.dispatcher import settle

PROBE_SPEC = dict(role="SATELLITE", frame="FRAME_PROBE", reactor="REACTOR_SOLAR_I", engine="ENGINE_IMPULSE_DRIVE_I",
                  speed=9, fuel_capacity=0, cargo_capacity=0, mounts=(), modules=())
H, A, B, C, U = "X1-H", "X1-A", "X1-B", "X1-C", "X1-U"


def gate(system: str) -> str:
    return f"{system}-G"


def market(system: str) -> str:
    return f"{system}-M"


def add_system(server: FakeServer, system: str, links: list[str], yard: int | None = None, built: bool = True,
               markets: int = 1) -> None:
    """`system`: a market M (30, 0), optionally selling probes at `yard`, `markets` - 1 more markets M2, M3, ... and
    a gate G (0, 0) linked to the gates of `links` (systems); `built` False leaves the gate under construction."""
    for n in range(markets):
        symbol = market(system) if n == 0 else f"{market(system)}{n + 1}"
        server.add_waypoint(symbol, 30 + 40 * n, 0)
        server.add_good(symbol, "IRON", price=100, volume=10)
    server.add_gate(gate(system), 0, 0, [gate(other) for other in links],
                    materials=None if built else {"FAB_MATS": (10, 0)})
    if yard is not None:
        server.add_shipyard(market(system), "SHIP_PROBE", price=yard, **PROBE_SPEC)


def add_probe(server: FakeServer, ship: str, where: str) -> None:
    server.add_ship(ship, where, status="IN_ORBIT", fuel=0, fuel_capacity=0, speed=9, role="SATELLITE",
                    frame="FRAME_PROBE", cargo_capacity=0)


def world(links: dict[str, list[str]], credits: int = 2_000_000, yards: dict[str, int] | None = None,
          markets: dict[str, int] | None = None, unbuilt: tuple[str, ...] = (U,), start: str = H) -> FakeServer:
    """The systems of `links` (system -> linked systems), with probe P1 at the gate of `start`. `yards`: system ->
    price of a probe there (default: only H, at 20,000); `markets`: system -> how many markets (default 1);
    `unbuilt`: systems whose gate is under construction."""
    server = FakeServer(credits=credits)
    yards, markets = {H: 20_000} if yards is None else yards, markets or {}
    for system, linked in links.items():
        add_system(server, system, linked, yards.get(system), system not in unbuilt, markets.get(system, 1))
    add_probe(server, "P1", gate(start))
    return server


def chain(**kwargs) -> FakeServer:
    """H - A - B - C in a row (every gate built), plus U (gate under construction) linked to H."""
    return world({H: [A, U], A: [H, B], B: [A, C], C: [B], U: [H]}, **kwargs)


def fan(**kwargs) -> FakeServer:
    """H linked to A, B and C (all built) and to U (under construction)."""
    return world({H: [A, B, C, U], A: [H], B: [H], C: [H], U: [H]}, **kwargs)


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


async def explore(server: FakeServer, state, store: StateStore | None = None):
    """Run `state` to its end on `server` with a SQL cache; the final state and the store."""
    store = store or StateStore.in_memory()
    final, _ = await run_actor(server, store, state, cache=sql_cache)
    return final, store


@asynccontextmanager
async def running(server: FakeServer, store: StateStore | None = None, with_dispatcher: bool = False):
    """A supervisor over `server` with a SQL cache (and a Dispatcher with no rules, for hand-overs): yields
    (supervisor, dispatcher or None)."""
    store = store or StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=sql_cache(store))
    async with Supervisor(ctx, store) as supervisor:
        dispatcher = Dispatcher(supervisor, DispatcherPolicy(rescan_seconds=None)) if with_dispatcher else None
        if dispatcher is not None:
            await dispatcher.start()
            await settle(supervisor, dispatcher)
        yield supervisor, dispatcher


async def until(condition, limit: int = 100_000) -> None:
    for _ in range(limit):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")
