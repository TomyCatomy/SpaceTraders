from datetime import timedelta

from actors.contract import ContractState, stop_contract
from actors.cyclical import CyclicalState, Prepare
from actors.deliver import DeliverContractState
from actors.fetch import FetchMarketState
from actors.mining import MineGoodState
from actors.multi_step import MultiStepSupplierState
from actors.sell import SellCargo, SellCargoState
from actors.sequence import SequenceState
from actors.supply import DirectTradeSupplierState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from models.systems.market import Market
from runtime.cache import SqlFetchCache
from runtime.parts import history
from runtime.state import Status
from runtime.store import StateStore

SYSTEM = "X1-TEST"
A1, S1, D4 = "X1-TEST-A1", "X1-TEST-S1", "X1-TEST-D4"
SALE = "POST /my/ships/{}/sell"


def world(ships: tuple[str, ...] = ("SHIP-1",)) -> FakeServer:
    """A1 (start, sells fuel only) -- S1 (30, 0) exports IRON_ORE at 40 -- D4 (60, 0) imports it at 90. Each ship waits
    at A1 holding 20 IRON_ORE, 3 GOLD (no one buys it) and 5 FUEL. Contract C1 (accepted) wants 20 IRON_ORE at D4."""
    server = FakeServer(credits=100_000)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(S1, 30, 0)
    server.add_waypoint(D4, 60, 0)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=40, volume=15)
    server.add_good(D4, "IRON_ORE", "IMPORT", price=90, volume=15)
    for ship in ships:
        server.add_ship(ship, A1)
        server.ships[ship].cargo = {"IRON_ORE": 20, "GOLD": 3, "FUEL": 5}
    server.contract("C1", ("IRON_ORE", D4, 20), accepted=True)
    return server


def seeded(store: StateStore) -> SqlFetchCache:
    """A cache with every market's prices, as a scout would have read them (once per database)."""
    cache = SqlFetchCache(store.engine)
    if cache.reader.markets(SYSTEM):
        return cache
    server = world()
    for symbol in server.waypoints:
        server.add_ship("PROBE-X", symbol, fuel=0, fuel_capacity=0)
        market = Market.model_validate(server._market({}, symbol).json()["data"])
        del server.ships["PROBE-X"]
        cache.store(FetchMarketState(system=SYSTEM, waypoint=symbol, result=market,
                                     fetched_at=server.clock.now() - timedelta(minutes=5)))
    return cache


def sell(ship: str = "SHIP-1") -> SellCargoState:
    return SellCargoState(ship=ship)


# --- SellCargo -----------------------------------------------------------------------------------------------------

async def test_sells_each_good_where_it_pays_best_and_keeps_the_rest():
    server, store = world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, sell(), cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert final.plan == {"IRON_ORE": D4} and final.sold == {"IRON_ORE": 20} and final.kept == {"GOLD": 3}
    assert final.earned == server.credits - 100_000 > 0
    assert server.ships["SHIP-1"].cargo == {"GOLD": 3, "FUEL": 5} and server.ships["SHIP-1"].location == D4
    assert server.calls.count(SALE.format("SHIP-1")) == 2  # 15 + 5: the market's trade volume


async def test_without_a_cache_nothing_is_known_and_everything_stays():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(), sell())
    assert final.status is Status.DONE and final.sold == {} and final.kept == {"GOLD": 3, "IRON_ORE": 20}
    assert calls == 1 and server.ships["SHIP-1"].location == A1  # one read of the ship


async def test_sell_cargo_is_crash_safe():
    report = await assert_crash_safe(world, sell, cache=seeded)
    assert report.scenarios == report.expected_scenarios
    assert SellCargo.State is SellCargoState


def floored() -> SellCargoState:
    return SellCargoState(ship="SHIP-1", min_price={"IRON_ORE": 80})


def falling() -> FakeServer:
    """D4 pays 90, and 20 less after each transaction of 15: only the first is at or above 80."""
    server = world()
    server.waypoints[D4].goods["IRON_ORE"].sell_step = 20
    return server


async def test_a_least_price_is_checked_before_each_transaction():
    server, store = falling(), StateStore.in_memory()
    final, _ = await run_actor(server, store, floored(), cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert final.sold == {"IRON_ORE": 15} and final.kept == {"GOLD": 3, "IRON_ORE": 5}
    assert server.ships["SHIP-1"].cargo["IRON_ORE"] == 5 and server.calls.count(SALE.format("SHIP-1")) == 1


async def test_a_sale_with_a_least_price_is_crash_safe():
    report = await assert_crash_safe(falling, floored, cache=seeded)
    assert report.scenarios == report.expected_scenarios


# --- the terminate part, from the suppliers and the contract ---------------------------------------------------------

def trader(ship: str = "SHIP-1", **kwargs) -> DirectTradeSupplierState:
    return DirectTradeSupplierState(good="IRON_ORE", ship=ship, market=S1, terminate=SellCargoState(ship=""), **kwargs)


async def test_a_terminate_batch_runs_only_the_terminate_part():
    server, store = world(), StateStore.in_memory()
    batch = trader(units=20, prepare=Prepare.TERMINATE, dropoff=DeliverContractState(contract_id="C1", good="IRON_ORE"))
    final, _ = await run_actor(server, store, batch, cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert [n.kind for n in history(final)] == ["cyclical", "sell_cargo"]  # no purchase, no delivery
    assert "POST /my/ships/SHIP-1/purchase" not in server.calls and server.ships["SHIP-1"].cargo.get("IRON_ORE") is None
    assert server.snapshot()["contracts"]["C1"] == (True, False, [0])


async def test_a_multi_step_terminate_batch_runs_every_ships_terminate_part():
    server, store = world(ships=("M1", "M2")), StateStore.in_memory()
    steps = [[CyclicalState(ship=m, task=MineGoodState(good="IRON_ORE", at=S1, units=0),
                            terminate=SellCargoState(ship="")) for m in ("M1", "M2")]]
    batch = MultiStepSupplierState(good="IRON_ORE", steps=steps, prepare=Prepare.TERMINATE)
    final, _ = await run_actor(server, store, batch, cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert (final.acquired, final.dropped, final.pipeline) == (0, 0, 0)
    assert all(server.ships[m].cargo == {"GOLD": 3, "FUEL": 5} for m in ("M1", "M2"))
    legs = [store.get(c) for c in store.children_of(final.actor_id)]
    assert sorted((leg.ship, leg.prepare, [n.kind for n in leg.results]) for leg in legs) == [
        ("M1", Prepare.TERMINATE, ["sell_cargo"]), ("M2", Prepare.TERMINATE, ["sell_cargo"])]


async def test_a_fulfilled_contract_winds_its_suppliers_down():
    server, store = world(), StateStore.in_memory()
    server.ships["SHIP-1"].cargo = {"FUEL": 5}
    final, _ = await run_actor(server, store, ContractState(contract_id="C1", suppliers=[trader(units=0)]),
                               cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and final.delivered == 20 and len(final.terminated) == 1
    wind_down = store.get(final.terminated[0])
    assert wind_down.prepare is Prepare.TERMINATE and wind_down.status is Status.DONE


async def test_a_stopped_contract_sends_nothing_more_and_winds_down():
    server, store = world(), StateStore.in_memory()
    stopped = ContractState(contract_id="C1", suppliers=[trader()], started=[0], stop_requested=True)
    final, _ = await run_actor(server, store, stopped, cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert not server.contracts["C1"].fulfilled and final.spawned_batches == 0
    assert server.ships["SHIP-1"].cargo == {"GOLD": 3, "FUEL": 5}  # the ship sold what it carried


async def test_a_stopped_contract_that_never_started_a_supplier_just_ends():
    final, calls = await run_actor(world(), StateStore.in_memory(),
                                   ContractState(contract_id="C1", suppliers=[trader()], stop_requested=True))
    assert final.status is Status.DONE and final.terminated == [] and not final.fulfilled


def test_stop_contract_reaches_a_contract_inside_another_actor():
    contract = ContractState(contract_id="C1", suppliers=[trader()], busy_until=None)
    holder = SequenceState(ship="SHIP-1", steps=[contract], sub=contract.model_copy(deep=True))
    stop_contract(holder)
    assert holder.sub.stop_requested  # the running one (its template is not a pending part any more)
    pending = SequenceState(ship="SHIP-1", steps=[contract])
    stop_contract(pending)
    assert pending.steps[0].stop_requested  # not started yet: it will start stopped
    alone = ContractState(contract_id="C1", suppliers=[trader()])
    stop_contract(alone)
    assert alone.stop_requested and alone.busy_until is not None  # it looks at once
    stop_contract(sell())  # other kinds: ignored
