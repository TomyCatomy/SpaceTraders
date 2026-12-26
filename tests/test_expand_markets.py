"""A discovered system's untapped market: a trader is bought, brought there through the gate and trades in a pool; a
run killed on the way buys and starts nothing twice, and a startup run's ship fund is cleared."""
from support.expand import hooks, options
from support.expand_markets import rich_neighbour, serving
from support.explore import A
from support.hq import on_loop
from support.startup_kill import killed_when, trade_pools

from runtime.budget import Budget
from runtime.store import StateStore
from scripts.expand import run_expand


def trades(store) -> list:
    return [s for s in store.load() if s.kind == "trade" and s.rounds_done > 0]


async def test_it_trades_inside_a_discovered_system_and_a_kill_buys_nothing_twice(tmp_path):
    server, store = rich_neighbour(), StateStore.in_memory()
    run = options(tmp_path, settle_seconds=10_000_000.0, buy_traders=True)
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
