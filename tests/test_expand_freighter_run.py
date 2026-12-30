"""A fresh expand run by itself: it buys a bulk freighter, has it brought to the system that pays it, and hauls with it
beside the run."""
import asyncio

from support.expand import hooks, options
from support.expand_markets import rich_neighbour, serving
from support.explore import H, market
from support.hq import on_loop
from support.startup_kill import killed_when, trade_pools

from runtime.store import StateStore
from scripts.expand import run_expand

FREIGHTER = dict(role="HAULER", frame="FRAME_BULK_FREIGHTER", speed=30, fuel_capacity=4000, cargo_capacity=490,
                 mounts=(), modules=())


async def test_it_buys_a_freighter_and_hauls_with_it(tmp_path):
    server, store = rich_neighbour(), StateStore.in_memory()
    server.credits = 20_000_000
    server.add_shipyard(market(H), "SHIP_BULK_FREIGHTER", price=4_000_000, **FREIGHTER)
    run = options(tmp_path, settle_seconds=10_000_000.0, buy_per_hour=1, buy_share=0.0,
                  haul_config={"min_profit": 1_000, "age_haircut": 0.0, "price_age": 1e9, "cash_share": 1.0})
    hook = hooks(server, store)
    hook.hq_serving = serving(store)
    hook.haul_sleep = lambda seconds: asyncio.sleep(0.001)

    def hauled() -> bool:
        report = tmp_path / "haul.json"
        return report.is_file() and '"hauls": [\n    {' in report.read_text()

    with on_loop():
        await killed_when(hauled, run_expand, run, hook, server)

    freighters = server.ships_of_frame("FRAME_BULK_FREIGHTER")
    assert freighters and len(server.ships_of_frame("FRAME_SHUTTLE")) <= 1  # rule 2: before it, one an hour
    name = freighters[0].symbol
    assert not any(f"ship:{name}" in pool.claims() for pool in trade_pools(store))  # the pools leave it to hauling
