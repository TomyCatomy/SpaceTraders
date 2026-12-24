"""A discovered system's untapped market: a trader is bought, brought there through the gate and trades in a pool; a
run killed on the way buys and starts nothing twice, and a startup run's ship fund is cleared."""
import httpx
from support.expand import hooks, options, world
from support.explore import A, H, market
from support.hq import on_loop
from support.startup_kill import killed_when, trade_pools

from runtime.budget import Budget
from runtime.store import StateStore
from scripts.expand import run_expand

SHUTTLE = dict(role="TRANSPORT", frame="FRAME_SHUTTLE", reactor="REACTOR_CHEMICAL_I",
               engine="ENGINE_IMPULSE_DRIVE_I", speed=10, fuel_capacity=400, cargo_capacity=40, mounts=(),
               modules=())


def rich_neighbour():
    """H sells shuttles (a probe is there to show the price); A, one jump away, has a route that pays well."""
    server = world()
    server.add_shipyard(market(H), "SHIP_LIGHT_SHUTTLE", price=110_000, **SHUTTLE)
    server.add_waypoint(f"{A}-BUY", 10, 0)
    server.add_waypoint(f"{A}-SELL", 20, 0)
    server.add_good(f"{A}-BUY", "COPPER", "EXPORT", price=100, volume=20)
    server.add_good(f"{A}-SELL", "COPPER", "IMPORT", price=3_100, volume=20, sell=3_000)
    server.add_ship("TESTER-Y", market(H), status="DOCKED", fuel=0, fuel_capacity=0, cargo_capacity=0,
                    frame="FRAME_PROBE", role="SATELLITE")
    return server


def serving(store):
    """What a startup run leaves in HQ: the yard's price in the cache, and a ship fund nothing will spend."""
    async def start(url: str) -> None:
        with on_loop():
            async with httpx.AsyncClient(base_url=url, timeout=60) as http:
                await http.post("/actors", json={"kind": "fetch_shipyard", "system": H, "waypoint": market(H)})
                await http.put("/budget/budgets/ships", json={"target": 1_900_000, "routes": [{"kind": "SHIP"}]})
    return start


def trades(store) -> list:
    return [s for s in store.load() if s.kind == "trade" and s.rounds_done > 0]


async def test_it_trades_inside_a_discovered_system_and_a_kill_buys_nothing_twice(tmp_path):
    server, store = rich_neighbour(), StateStore.in_memory()
    run = options(tmp_path, settle_seconds=10_000_000.0)
    hook = hooks(server, store)
    hook.hq_serving = serving(store)
    before = len(server.ships)

    with on_loop():
        await killed_when(lambda: server.ships_of_frame("FRAME_SHUTTLE"), run_expand, run, hook, server)
        hook = hooks(server, store)
        await killed_when(lambda: trades(store), run_expand, run, hook, server)

    shuttles = server.ships_of_frame("FRAME_SHUTTLE")
    assert len(shuttles) == 1 and shuttles[0].location.startswith(A)
    assert len(trade_pools(store)) == 1 and len(server.ships) > before
    assert "ships" not in set(Budget(store.engine, server.clock).specs)
