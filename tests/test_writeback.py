"""Write-back: action responses update the SQL cache (runtime/cache.py "Write-back", runtime/writeback.py)."""
from datetime import timedelta

import pytest
from support.cache import T0, fetch, market, new_cache, store_market
from support.contract import order as contract_order
from support.contract import world as contract_world
from support.trade import order as trade_order
from support.trade import seeded_cache
from support.trade import world as trade_world
from support.travel import line_world, travel

from actors.fetch import FetchAgentState, FetchContractState, FetchShipState
from actors.navigate import NavigateState
from harness.crash import Crash, assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import Fuel, Ship, ShipCooldown
from models.systems.market import Transaction
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.writeback import note_response, note_ship

SEC = timedelta(seconds=1)
HOUR = timedelta(hours=1)


def server_ship(server: FakeServer, symbol: str = "SHIP-1") -> Ship:
    return Ship.model_validate(server._ship_json(server.ships[symbol]))


def assert_cache_matches(server: FakeServer, cache: SqlFetchCache, symbol: str = "SHIP-1") -> None:
    """The cached ship's nav, fuel and cargo and the cached agent's credits are the server's."""
    server._advance()
    real, cached = server_ship(server, symbol), cache.reader.ship(symbol).value
    assert cached.nav == real.nav
    assert (cached.fuel.current, cached.fuel.capacity) == (real.fuel.current, real.fuel.capacity)
    assert cached.cargo == real.cargo
    agent = cache.reader.agent()
    if agent is not None:
        assert agent.value.credits == server.credits


def transaction(type_: str, price: int, good: str = "IRON_ORE", waypoint: str = "X1-TEST-A1") -> Transaction:
    return Transaction(waypointSymbol=waypoint, shipSymbol="SHIP-1", tradeSymbol=good, type=type_, units=1,
                       pricePerUnit=price, totalPrice=price, timestamp=T0)


# --- the cache's write API ---------------------------------------------------------------------------------------

def test_parts_of_an_unknown_ship_are_not_stored():
    cache = new_cache()
    assert not cache.note_ship_parts("SHIP-9", T0, fuel=Fuel(current=1, capacity=2))
    assert cache.reader.ship("SHIP-9") is None


async def test_a_ship_is_as_fresh_as_its_stalest_part():
    server, cache = line_world(), new_cache()
    await fetch(server, cache, FetchShipState(ship="SHIP-1"))  # read at T0
    ship = server_ship(server)
    nav = ship.nav.model_copy(update={"status": "IN_ORBIT"})
    assert cache.note_ship_parts("SHIP-1", T0 + 10 * SEC, nav=nav, fuel=Fuel(current=5, capacity=400))
    cached = cache.reader.ship("SHIP-1")
    assert cached.value.nav.status == "IN_ORBIT" and cached.value.fuel.current == 5
    assert cached.fetched_at == T0  # cargo and cooldown are still from T0
    assert cache.reader.ships(waypoint="X1-TEST-A1")[0].value.nav.status == "IN_ORBIT"

    cooldown = ShipCooldown(shipSymbol="SHIP-1", totalSeconds=70, remainingSeconds=70)
    cache.note_ship_parts("SHIP-1", T0 + 20 * SEC, cargo=ship.cargo, cooldown=cooldown)
    assert cache.reader.ship("SHIP-1").fetched_at == T0 + 10 * SEC  # nav and fuel are the oldest now
    cache.note_ship_parts("SHIP-1", T0 + 20 * SEC, nav=nav, fuel=Fuel(current=5, capacity=400))
    assert cache.lookup(FetchShipState(ship="SHIP-1"))[1] == T0 + 20 * SEC

    # Older knowledge never overwrites newer: a stale patch, and a stale full read (a replayed step).
    cache.note_ship_parts("SHIP-1", T0 + 5 * SEC, fuel=Fuel(current=99, capacity=400))
    cache.note_ship(ship, T0 + 15 * SEC)
    cached = cache.reader.ship("SHIP-1")
    assert cached.value.fuel.current == 5 and cached.value.nav.status == "IN_ORBIT"
    assert cached.value.cooldown.totalSeconds == 70 and cached.fetched_at == T0 + 20 * SEC
    cache.note_ship(ship, T0 + 30 * SEC)  # a newer full read replaces everything
    cached = cache.reader.ship("SHIP-1")
    assert cached.value == ship and cached.fetched_at == T0 + 30 * SEC


async def test_patched_ship_answers_fetches_by_its_stalest_part():
    server, cache = line_world(), new_cache()
    await fetch(server, cache, FetchShipState(ship="SHIP-1"))
    server.clock.advance(3600)
    cache.note_ship_parts("SHIP-1", server.clock.now(), fuel=Fuel(current=7, capacity=400))
    stale = await fetch(server, cache, FetchShipState(ship="SHIP-1", max_age=10 * SEC))
    assert not stale.from_cache  # nav, cargo and cooldown are an hour old


def test_agent_writes_keep_the_newest():
    cache = new_cache()
    agent = Agent(accountId="a", symbol="TESTER", headquarters="X1-TEST-A1", credits=10, startingFaction="COSMIC",
                  shipCount=1)
    cache.note_agent(agent.model_copy(update={"credits": 20}), T0 + SEC)
    cache.note_agent(agent, T0)  # older: ignored
    assert cache.reader.agent().value.credits == 20
    assert cache.lookup(FetchAgentState())[1] == T0 + SEC


def test_transactions_record_one_side_of_a_price():
    cache = new_cache()
    assert not cache.note_transaction(transaction("PURCHASE", 45), T0)  # market never read: skipped
    store_market(cache, market("X1-TEST-A1", exports=["IRON_ORE"], prices={"IRON_ORE": (40, 30)}), T0)
    assert not cache.note_transaction(transaction("PURCHASE", 0), T0 + SEC)  # free (refuel from cargo)
    assert cache.note_transaction(transaction("PURCHASE", 45), T0 + SEC)
    price = cache.reader.prices("IRON_ORE")[0]
    assert (price.purchase_price, price.sell_price) == (45, 30)
    assert (price.purchase_at, price.sell_at, price.prices_at) == (T0 + SEC, T0, T0)  # the pair is as old as T0
    assert cache.reader.prices("IRON_ORE", since=T0 + SEC) == []

    assert cache.note_transaction(transaction("SELL", 28), T0 + 2 * SEC)
    price = cache.reader.prices("IRON_ORE", since=T0 + SEC)[0]
    assert (price.purchase_price, price.sell_price, price.prices_at) == (45, 28, T0 + SEC)
    assert not cache.note_transaction(transaction("PURCHASE", 99), T0)  # older than what is known
    # A full read older than a transaction keeps the transaction's side; the other side is taken.
    store_market(cache, market("X1-TEST-A1", exports=["IRON_ORE"], prices={"IRON_ORE": (41, 31)}), T0 + 1.5 * SEC)
    price = cache.reader.prices("IRON_ORE")[0]
    assert (price.purchase_price, price.sell_price) == (41, 28)
    assert cache.reader.market("X1-TEST-A1").market.tradeGoods[0].purchasePrice == 41  # the last full read


def test_contracts_are_cached_and_answer_max_age_fetches():
    server, cache = contract_world(), new_cache()
    contract = Contract.model_validate(server._contract_json(server.contracts["C1"]))
    cache.note_contract(contract.model_copy(update={"accepted": True}), T0 + SEC)
    cache.note_contract(contract, T0)  # older: ignored
    result, at = cache.lookup(FetchContractState(contract_id="C1"))
    assert result.accepted and at == T0 + SEC
    assert [c.value.id for c in cache.reader.contracts()] == ["C1"]


def test_helpers_skip_caches_without_write_back():
    class ReadOnlyCache:
        def lookup(self, request):
            return None

        def store(self, request):
            pass

    server = line_world()
    ship = server_ship(server)
    for cache in (None, ReadOnlyCache()):
        ctx = StepContext(None, server.clock, cache=cache)
        note_response(ctx, "SHIP-1", ship)
        note_ship(ctx, ship)


# --- actors leave the cache up to date ------------------------------------------------------------------------------

def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


async def expect_hit(server: FakeServer, cache: SqlFetchCache, max_age: timedelta = HOUR) -> None:
    before = len(server.calls)
    hit = await fetch(server, cache, FetchShipState(ship="SHIP-1", max_age=max_age))
    assert hit.from_cache and len(server.calls) == before
    real = server_ship(server)
    assert (hit.result.nav, hit.result.cargo, hit.result.fuel.current) == (real.nav, real.cargo, real.fuel.current)


async def test_travel_with_cargo_fuel_leaves_ship_and_agent_cached():
    server, store = line_world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, travel(dest="X1-TEST-L4"), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    cache = sql_cache(store)
    assert_cache_matches(server, cache)  # nav DOCKED at L4, the tank refilled from the hold, the hold empty
    assert cache.reader.agent().value.credits == server.credits  # from the FUEL purchase
    await expect_hit(server, cache)


async def test_navigate_updates_a_cached_ship():
    server = line_world()
    cache = new_cache()
    await fetch(server, cache, FetchShipState(ship="SHIP-1"))
    server.clock.advance(60)
    final, _ = await run_actor(server, StateStore.in_memory(), NavigateState(ship="SHIP-1", dest="X1-TEST-W1"),
                               cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    assert_cache_matches(server, cache)
    # The whole ship counts as fresh as its stalest part: cargo and cooldown are from the read before the trip.
    cached = cache.reader.ship("SHIP-1")
    assert cached.fetched_at == T0 and cached.value.nav.status == "DOCKED"
    await expect_hit(server, cache, max_age=2 * HOUR)


async def test_contract_run_leaves_ship_contract_and_agent_cached():
    server, store = contract_world(units=30, ships=1), StateStore.in_memory()
    final, _ = await run_actor(server, store, contract_order(), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    cache = sql_cache(store)
    assert_cache_matches(server, cache)
    contract = cache.reader.contract("C1").value
    assert contract.fulfilled and contract.terms.deliver[0].unitsFulfilled == 30
    await expect_hit(server, cache)


async def test_trade_run_leaves_ship_agent_and_prices_cached():
    server, store = trade_world(price_step=1, sell_step=1), StateStore.in_memory()
    final, _ = await run_actor(server, store, trade_order(), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    cache = sql_cache(store)
    assert_cache_matches(server, cache)
    await expect_hit(server, cache)


# --- crash safety ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["before", "after"])
async def test_cache_converges_after_any_crash(mode):
    """Crash a cargo-fuel trip at every request, resume it: the cache ends up matching the server every time."""
    _, reference_calls = await run_actor(line_world(), StateStore.in_memory(), travel(dest="X1-TEST-L4"),
                                         cache=sql_cache)
    for crash_at in range(reference_calls):
        server, store, state = line_world(), StateStore.in_memory(), travel(dest="X1-TEST-L4")
        with pytest.raises(Crash):
            await run_actor(server, store, state, crash_at=crash_at, mode=mode, cache=sql_cache)
        final, _ = await run_actor(server, store, actor_id=state.actor_id, cache=sql_cache)
        assert final.status is Status.DONE, (crash_at, final.last_error)
        assert_cache_matches(server, sql_cache(store))


async def test_navigate_with_the_cache_is_crash_safe():
    def cache_with_ship(store: StateStore) -> SqlFetchCache:
        """The ship already cached, so every hop step writes back."""
        cache = sql_cache(store)
        if cache.reader.ship("SHIP-1") is None:
            server = line_world()
            cache.note_ship(server_ship(server), server.clock.now())
        return cache

    await assert_crash_safe(line_world, lambda: NavigateState(ship="SHIP-1", dest="X1-TEST-W1"),
                            cache=cache_with_ship)
