"""A run that failed with goods aboard: the next trade or contract job sells or delivers them first."""
from support.contract_plan import plan, run, sql_cache
from support.contract_plan import world as contract_world
from support.trade import order, seed, seeded_cache, world

from actors.fetch import FetchContractState
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def full_hold():
    return world(cargo={"COPPER": 40})


async def test_a_trade_with_a_full_hold_sells_it_first():
    server, store = full_hold(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    sells = [c for c in server.calls if c.endswith("/sell")]
    assert sells and server.calls.index(sells[0]) < next(
        (i for i, c in enumerate(server.calls) if c.endswith("/purchase")), len(server.calls))
    assert server.snapshot()["cargo"] == {"SHIP-1": []}


async def test_a_trade_delivers_what_an_open_contract_wants():
    server, store = world(cargo={"COPPER": 40}), StateStore.in_memory()
    contract = server.contract("C1", ("COPPER", "X1-TEST-S2", 25), accepted=True)
    cache = seed(SqlFetchCache(store.engine), server)
    seen, _ = await run_actor(server, store, FetchContractState(contract_id="C1"), cache=lambda st: cache)
    assert seen.status is Status.DONE, seen.last_error
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert contract.terms[0].fulfilled == 25
    assert server.snapshot()["cargo"] == {"SHIP-1": []}  # the rest is sold


async def test_selling_a_full_hold_is_crash_safe():
    await assert_crash_safe(full_hold, order, cache=seeded_cache)


def loaded_hauler():
    server = contract_world(accepted=True, good="IRON_ORE")
    server.ships["SHIP-1"].cargo = {"IRON_ORE": 30}
    return server


async def test_a_restarted_contract_delivers_what_is_aboard_without_buying():
    server = loaded_hauler()
    final = await run(server, plan())
    assert final.status is Status.DONE and final.fulfilled, final.last_error
    assert not any(c.endswith("/purchase") for c in server.calls)


async def test_delivering_what_is_aboard_is_crash_safe():
    await assert_crash_safe(loaded_hauler, plan, cache=sql_cache)
