"""Write-back records which actor made a purchase or sale, and a traded round shows in the trade log."""
from support.trade import order, seeded_cache, world

from harness.crash_actor import run_actor
from hq.trade_reads import trade_rows
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.trades import totals, trade_log


async def test_a_trade_round_is_a_completed_trade_in_the_log():
    server, store = world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, order(burn=False), cache=seeded_cache)
    rows = trade_rows(SqlFetchCache(store.engine).reader)
    assert {r.source for r in rows if r.good != "FUEL"} == {"trade"}
    found = totals(trade_log(rows, {}, []))
    assert found.trades == 1 and found.net == final.profit > 0 and found.units == final.sold
