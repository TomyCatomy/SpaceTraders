"""Every extraction sale (transport, extractor selling on the spot, keep -> sell fallback) is on the ledger under the
extraction operation's id."""
import pytest
from support.extraction import extraction, mine_site, seed, seeded_cache
from support.extraction import world as mine_world
from support.sell_here import here_site, sell_here_world, selling_here

from harness.crash import run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def sales(cache: SqlFetchCache):
    return [e for e in cache.reader.ledger(limit=None) if e.kind == "SELL"]


def sell_here_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), sell_here_world())


@pytest.mark.parametrize("case", ["transport", "here", "keep_fallback"])
async def test_sales_are_tagged_with_the_extraction_operation(case):
    store = StateStore.in_memory()
    if case == "transport":
        server, state, make = mine_world(), extraction([mine_site()], max_trips=1), seeded_cache
    elif case == "here":
        server, state, make = sell_here_world(), selling_here(max_trips=2), sell_here_cache
    else:  # a kept good with no store room falls back to its site's sale mode
        site = here_site(goods={"HYDROCARBON": "keep"}, backup={"HYDROCARBON": "here"})
        server, state, make = sell_here_world(), selling_here([site], max_trips=2), sell_here_cache
    final, _ = await run_actor(server, store, state, cache=make)
    assert final.status is Status.DONE, final.last_error
    rows = sales(make(store))
    assert rows, "the run sold nothing"
    assert {e.ship for e in rows} == ({"T1"} if case == "transport" else {"D1"}), {e.ship for e in rows}
    assert {(e.operation_id, e.actor_id) for e in rows} == {(final.actor_id, final.actor_id)}
