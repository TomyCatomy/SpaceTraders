"""The ledger: credit movements from action responses, attributed to ships and actors, and summed as earnings."""
import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from support.allocation import allocation_world, start_pool
from support.contract_plan import plan, world
from support.hq import running_hq

from harness.crash import run_actor
from models.contracts.contract import Contract
from models.systems.market import Transaction
from models.systems.shipyard import ShipyardTransaction
from runtime.cache import SqlFetchCache
from runtime.ledger import ledger_entries
from runtime.state import Status
from runtime.store import StateStore
from runtime.writeback import note_response

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def market(type_: str, total: int, ship: str = "SHIP-1", at: datetime = T0) -> Transaction:
    return Transaction(waypointSymbol="X1-TEST-A1", shipSymbol=ship, tradeSymbol="IRON_ORE", type=type_, units=10,
                       pricePerUnit=total // 10, totalPrice=total, timestamp=at)


def contract(accepted: bool, fulfilled: bool) -> Contract:
    return Contract.model_validate(world()._contract_json(world().contracts["C1"])).model_copy(
        update={"accepted": accepted, "fulfilled": fulfilled})


def test_entries_of_each_kind_of_response():
    [sale] = ledger_entries("SHIP-1", SimpleNamespace(transaction=market("SELL", 900)), ("a1", "trade"))
    assert (sale["kind"], sale["amount"], sale["ship"], sale["actor_id"], sale["actor_kind"]) == (
        "SELL", 900, "SHIP-1", "a1", "trade")
    [buy] = ledger_entries("SHIP-1", SimpleNamespace(transaction=market("PURCHASE", 400)))
    assert (buy["amount"], buy["actor_id"]) == (-400, None)
    ship = ShipyardTransaction(waypointSymbol="X1-TEST-A1", shipSymbol="SHIP_PROBE", shipType="SHIP_PROBE",
                               price=25_000, agentSymbol="ME", timestamp=T0)
    [bought] = ledger_entries(None, SimpleNamespace(transaction=ship, agent=object()))
    assert (bought["kind"], bought["amount"], bought["good"]) == ("SHIP_PURCHASE", -25_000, "SHIP_PROBE")

    agent = object()
    [accepted] = ledger_entries(None, SimpleNamespace(contract=contract(True, False), agent=agent))
    [fulfilled] = ledger_entries(None, SimpleNamespace(contract=contract(True, True), agent=agent))
    assert (accepted["amount"], fulfilled["amount"]) == (1_000, 5_000) and accepted["key"] != fulfilled["key"]
    assert ledger_entries("SHIP-1", SimpleNamespace(contract=contract(True, False))) == []  # a delivery: no agent
    assert ledger_entries("SHIP-1", SimpleNamespace(nav=object())) == []


def test_a_replayed_entry_is_recorded_once_and_earnings_add_up():
    cache = SqlFetchCache(StateStore.in_memory().engine)
    sale = ledger_entries("SHIP-1", SimpleNamespace(transaction=market("SELL", 900)), ("a1", "trade"))
    assert cache.note_ledger(sale, T0) == 1 and cache.note_ledger(sale, T0) == 0
    cache.note_ledger(ledger_entries("SHIP-2", SimpleNamespace(transaction=market("PURCHASE", 300, "SHIP-2",
                                                                                   T0 + timedelta(hours=2))),
                                     ("p1", "multi_ship")), T0)
    earnings = cache.reader.earnings()
    assert (earnings.total.earned, earnings.total.spent, earnings.total.net) == (900, 300, 600)
    assert [(b.key, b.net) for b in earnings.by_ship] == [("SHIP-1", 900), ("SHIP-2", -300)]
    assert [(b.key, b.kind) for b in earnings.by_actor] == [("a1", "trade"), ("p1", "multi_ship")]
    assert [b.key for b in cache.reader.earnings(T0 + timedelta(hours=1)).by_ship] == ["SHIP-2"]
    assert [e.ship for e in cache.reader.ledger()] == ["SHIP-2", "SHIP-1"]  # newest first


async def test_a_contract_run_leaves_a_ledger_that_matches_the_credits():
    server, store = world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, plan(contract_id="C1"), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    earnings = SqlFetchCache(store.engine).reader.earnings()
    assert earnings.total.net == server.snapshot()["credits"] - 100_000 == 1_000 - 30 * 40 + 5_000
    assert {b.key: b.net for b in earnings.by_kind} == {"CONTRACT": 6_000, "PURCHASE": -1_200}
    # the hauler's purchases (it worked for the plan) and the payments (the plan's own steps) all count for the plan
    assert [(b.key, b.kind, b.net) for b in earnings.by_actor] == [(final.actor_id, "contract_plan", 4_800)]


async def test_write_back_attributes_a_pool_ships_movement_to_the_pool():
    async with allocation_world() as (supervisor, dispatcher):
        pool_id = await start_pool(dispatcher, ["SHIP-1"])
        cache = SqlFetchCache(StateStore.in_memory().engine)
        ctx = dataclasses.replace(supervisor.ctx, cache=cache)
        note_response(ctx, "SHIP-1", SimpleNamespace(transaction=market("SELL", 500)))
        [entry] = cache.reader.ledger()
        assert (entry.ship, entry.actor_id, entry.actor_kind, entry.amount) == ("SHIP-1", pool_id, "multi_ship", 500)


async def test_hq_serves_earnings_and_the_ledger():
    async with running_hq() as hq:
        now = hq.server.clock.now()
        hq.cache.note_ledger(ledger_entries("SHIP-1", SimpleNamespace(transaction=market("SELL", 700, at=now))), now)
        hq.cache.note_ledger(ledger_entries("SHIP-2", SimpleNamespace(
            transaction=market("PURCHASE", 200, "SHIP-2", now - timedelta(hours=3)))), now)
        earnings = (await hq.http.get("/earnings")).json()
        assert earnings["total"]["net"] == 500 and [b["key"] for b in earnings["by_ship"]] == ["SHIP-1", "SHIP-2"]
        assert (await hq.http.get("/earnings", params={"hours": 1})).json()["total"]["net"] == 700
        ledger = (await hq.http.get("/ledger", params={"limit": 1})).json()
        assert [(e["ship"], e["amount"]) for e in ledger] == [("SHIP-1", 700)]
        assert (await hq.http.get("/earnings", params={"hours": 0})).status_code == 422
