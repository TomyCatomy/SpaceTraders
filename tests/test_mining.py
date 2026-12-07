from datetime import timedelta

import httpx
import pytest

from actors.jobs import JOBS, JobContext, ShipInfo
from actors.mining import (
    HaulerState,
    MineContractState,
    MinerState,
    MiningError,
    can_mine,
    mine_contract_job,
    request_stop,
)
from client.errors import PERMANENT_ERROR_CODES, TRANSFER_TARGET_CODES, error_code
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.fleet.survey import Survey
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

A1, AST, AST2 = "X1-TEST-A1", "X1-TEST-AST", "X1-TEST-AST2"
LASER = "MOUNT_MINING_LASER_I"  # FakeServer: 4 units per extraction, 60 s cooldown
POLL = timedelta(minutes=10)
NEVER = timedelta(days=30)  # max_wait: haulers leave full (FakeClock jumps for every sleeper, so time runs fast)


def world(need: int = 16, hauler_capacity: int = 16, miners: tuple[str, ...] = ("M1", "M2"),
          miner_mounts: tuple[str, ...] = (LASER,), deposits: tuple[str, ...] = ("IRON_ORE",) * 3 + ("QUARTZ_SAND",),
          accepted: bool = False) -> FakeServer:
    """
    A1 (0, 0): market, fuel, the delivery waypoint. AST (30, 40): a common-metal asteroid, 50 units away. Miners
    (8-unit holds) in orbit at AST; the hauler H1 docked at A1, slow (speed 2: 640 s per leg), so the miners fill their
    holds while it flies. Contract C1: `need` IRON_ORE to A1.
    """
    server = FakeServer()
    server.add_waypoint(A1, 0, 0)
    server.add_asteroid(AST, 30, 40, list(deposits))
    for symbol in miners:
        server.add_ship(symbol, AST, status="IN_ORBIT", mounts=list(miner_mounts), cargo_capacity=8, fuel=100,
                        fuel_capacity=100, speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    server.add_ship("H1", A1, cargo_capacity=hauler_capacity, speed=2, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    server.contract("C1", ("IRON_ORE", A1, need), on_accepted=1_000, on_fulfilled=5_000, accepted=accepted)
    return server


def order(**kwargs) -> MineContractState:
    kwargs.setdefault("miners", ["M1", "M2"])
    kwargs.setdefault("haulers", ["H1"])
    kwargs.setdefault("contract_id", "C1")
    kwargs.setdefault("waypoint", AST)
    kwargs.setdefault("poll", POLL)
    kwargs.setdefault("max_wait", NEVER)
    return MineContractState(**kwargs)


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def children(store: StateStore, parent: MineContractState) -> list:
    return [store.get(c) for c in store.children_of(parent.actor_id)]


def survey(server: FakeServer, signature: str, deposits: list[str], size: str = "SMALL", minutes: int = 60 * 24 * 7,
           handed_out: bool = True) -> Survey:
    """A survey of AST as the server would hand it out (`handed_out=False`: one the server never made)."""
    expiration = (server.clock.now() + timedelta(minutes=minutes)).isoformat(timespec="milliseconds")
    raw = {"signature": signature, "symbol": AST, "deposits": [{"symbol": d} for d in deposits], "size": size,
           "expiration": expiration.replace("+00:00", "Z")}
    if handed_out:
        server.surveys[signature] = raw
    return Survey.model_validate(raw)


# --- client and FakeServer -----------------------------------------------------------------------------------------

async def test_client_extracts_transfers_and_jettisons_under_the_api_rules():
    server = world()
    server.ships["H1"].location, server.ships["H1"].status = AST, "IN_ORBIT"
    client = make_api(server.transport())
    result = await client.fleet.extract("M1")
    assert (result.extraction.shipSymbol, result.extraction.yield_.symbol, result.extraction.yield_.units) == (
        "M1", "IRON_ORE", 4)
    assert result.cooldown.remainingSeconds == 60 and result.cargo.units == 4
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.extract("M1")
    assert error_code(caught.value) == 4000  # cooldown

    moved = await client.fleet.transfer("M1", "IRON_ORE", 3, "H1")
    assert moved.cargo.units == 1 and moved.targetCargo.units == 3
    server.ships["H1"].status = "DOCKED"
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.transfer("M1", "IRON_ORE", 1, "H1")
    assert error_code(caught.value) == 4271  # one docked, one in orbit
    server.ships["H1"].status, server.ships["H1"].location = "IN_ORBIT", A1
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.transfer("M1", "IRON_ORE", 1, "H1")
    assert error_code(caught.value) == 4234  # not at the same waypoint
    server.ships["H1"].location, server.ships["H1"].cargo = AST, {"IRON_ORE": 16}
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.transfer("M1", "IRON_ORE", 1, "H1")
    assert error_code(caught.value) == 4217  # no room
    assert {4217, 4234, 4271} == TRANSFER_TARGET_CODES and not TRANSFER_TARGET_CODES & PERMANENT_ERROR_CODES

    dumped = await client.fleet.jettison("M1", "IRON_ORE", 1)
    assert dumped.cargo.units == 0
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.jettison("M1", "IRON_ORE", 1)
    assert error_code(caught.value) == 4218


async def test_fake_server_extraction_with_surveys_and_a_full_hold():
    server = world(miners=("M1",))
    client = make_api(server.transport())
    good = survey(server, "S-GOOD", ["IRON_ORE", "COPPER_ORE"], size="SMALL")
    forged = survey(server, "S-FORGED", ["IRON_ORE"], handed_out=False)
    old = survey(server, "S-OLD", ["IRON_ORE"], minutes=-1)
    codes = []
    for s in (forged, old):
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await client.fleet.extract_with_survey("M1", s)
        codes.append(error_code(caught.value))
    assert codes == [4220, 4221]
    yields = []
    for _ in range(2):  # 8-unit hold: two extractions of 4
        server.clock.advance(60)
        yields.append((await client.fleet.extract_with_survey("M1", good)).extraction.yield_.symbol)
    assert yields == ["IRON_ORE", "COPPER_ORE"]  # the survey's deposits in turn
    server.clock.advance(60)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.extract("M1")
    assert error_code(caught.value) == 4228  # hold full
    server.ships["M1"].cargo = {}
    await client.fleet.extract_with_survey("M1", good)  # SMALL: three uses
    server.clock.advance(60)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.extract_with_survey("M1", good)
    assert error_code(caught.value) == 4224  # exhausted


def test_can_mine_and_error_codes():
    assert can_mine(["MOUNT_MINING_LASER_II"]) and not can_mine(["MOUNT_SURVEYOR_I"])
    assert {4231, 4232, 4233, 4261} <= PERMANENT_ERROR_CODES
    assert not {4000, 4217, 4218, 4219, 4228, 4234, 4253, 4271} & PERMANENT_ERROR_CODES


# --- the actors ----------------------------------------------------------------------------------------------------

async def test_two_miners_and_a_hauler_fulfil_a_contract():
    server = world()
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order())
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and server.credits == 100_000 + 6_000  # no fuel bought: 400 is plenty
    assert final.earned == 6_000 and final.delivered == 16 and final.transferred == 16
    assert final.stop_reason == "H1 delivered the last units of IRON_ORE"
    # The miners stayed at the asteroid and mined until stopped; quartz was jettisoned (unless just extracted).
    for miner in ("M1", "M2"):
        ship = server.ships[miner]
        assert (ship.location, ship.status) == (AST, "IN_ORBIT") and set(ship.cargo) <= {"IRON_ORE", "QUARTZ_SAND"}
    assert final.jettisoned.get("QUARTZ_SAND", 0) > 0
    mined = sum(units for _, good, units, _ in server.extractions if good == "IRON_ORE")
    held = sum(ship.cargo.get("IRON_ORE", 0) for ship in server.ships.values())
    assert mined == 16 + held  # nothing lost or doubled on the way
    hauler = server.ships["H1"]
    assert (hauler.location, hauler.status, hauler.cargo) == (A1, "DOCKED", {})
    assert not any(" 409" in c for c in server.calls)
    kids = children(store, final)
    assert sorted((k.kind, k.ship, k.status) for k in kids) == [
        ("contract_hauler", "H1", Status.DONE), ("contract_miner", "M1", Status.DONE),
        ("contract_miner", "M2", Status.DONE)]
    assert all(k.stop_requested for k in kids if k.ship != "H1")
    assert store.leases() == {}


async def test_the_hauler_leaves_after_max_wait_and_comes_back_for_the_rest():
    # One miner (4 units a minute) cannot fill the 40-unit hold within max_wait: the hauler takes what it has.
    server = world(need=20, hauler_capacity=40, miners=("M1",), deposits=("IRON_ORE",))
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order(miners=["M1"], max_wait=timedelta(minutes=3)))
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled
    hauler = next(k for k in children(store, final) if k.ship == "H1")
    assert hauler.trips >= 2 and hauler.delivered == 20


async def test_miner_extracts_with_the_best_survey_and_drops_unusable_ones():
    server = world(miners=("M1",), deposits=("QUARTZ_SAND",))  # without a survey it only finds quartz
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    now = server.clock.now()
    cache.store_surveys([survey(server, "S-FORGED", ["IRON_ORE"], size="LARGE", handed_out=False),  # best, but 4220
                         survey(server, "S-SMALL", ["IRON_ORE", "IRON_ORE", "QUARTZ_SAND"], size="SMALL"),
                         survey(server, "S-WORSE", ["IRON_ORE", "QUARTZ_SAND"], size="LARGE")], now)
    final, _ = await run_actor(server, store, order(miners=["M1"]), cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    miner = next(k for k in children(store, final) if k.ship == "M1")
    used = [s for _, _, _, s in server.extractions]
    assert used[:3] == ["S-SMALL"] * 3  # the best valid share first, until exhausted (SMALL: 3 uses)
    assert set(used[3:12]) == {"S-WORSE"} and len(used) > 3  # then the next one (LARGE: 9 uses)
    assert miner.surveys_dropped == 2  # the forged one (4220) and the exhausted one (4224)
    left = {v.signature for v in cache.reader.surveys(waypoint=AST, valid_at=server.clock.now())}
    assert left == {"S-WORSE"}


async def test_a_miner_with_a_surveyor_surveys_when_no_survey_has_the_good():
    server = world(miners=("M1",), miner_mounts=(LASER, "MOUNT_SURVEYOR_I"))
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order(miners=["M1"]), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    miner = next(k for k in children(store, final) if k.ship == "M1")
    assert miner.surveys_made >= 1 and server.calls.index("POST /my/ships/M1/survey") < server.calls.index(
        "POST /my/ships/M1/extract/survey")
    assert not any(" 409" in c for c in server.calls)


async def test_the_mine_is_picked_from_cached_surveys_else_from_the_traits():
    server = world()
    server.add_asteroid(AST2, 36, 48, ["IRON_ORE"], traits=("MINERAL_DEPOSITS",))
    server.ships["H1"].location = A1
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    raw = survey(server, "S-AST2", ["IRON_ORE"], size="LARGE").to_api()
    raw["symbol"] = AST2
    server.surveys["S-AST2"] = raw
    cache.store_surveys([Survey.model_validate(raw)], server.clock.now())
    picked = order(waypoint=None)
    first = await run_actor(server, store, picked, cache=lambda _: cache)
    assert first[0].status is Status.DONE and (first[0].mine_at, first[0].picked_by) == (AST2, "surveys")

    server = world()
    server.add_asteroid(AST2, 36, 48, ["IRON_ORE"], traits=("MINERAL_DEPOSITS",))
    final, _ = await run_actor(server, StateStore.in_memory(), order(waypoint=None))
    assert final.status is Status.DONE and (final.mine_at, final.picked_by) == (AST, "traits")  # common metals


async def test_a_failed_child_is_restarted_while_the_others_keep_working():
    server = world()
    reads = []

    def hook(call: str) -> None:  # M2 has no laser on its first own read (its miner fails), then gets it back
        if call == "GET /my/ships/M2":
            reads.append(call)
            server.ships["M2"].mounts = [] if len(reads) == 1 else [LASER]
    server.on_request = hook
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order())
    assert final.status is Status.DONE, final.last_error
    assert final.restarts == {"M2": 1} and "no mining laser" in final.problems["M2"]
    assert sorted((k.ship, k.status) for k in children(store, final)) == [
        ("H1", Status.DONE), ("M1", Status.DONE), ("M2", Status.DONE), ("M2", Status.FAILED)]
    assert server.contracts["C1"].fulfilled


async def test_it_fails_once_every_miner_is_given_up():
    server = world(miners=("M1",))
    server.on_request = lambda call: server.ships["M1"].mounts.clear() if call == "GET /my/ships/M1" else None
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order(miners=["M1"], max_restarts=1))
    assert final.status is Status.FAILED and "every miner was given up" in final.last_error
    assert final.given_up == ["M1"] and store.leases() == {}
    assert sorted((k.ship, k.status) for k in children(store, final)) == [
        ("H1", Status.DONE), ("M1", Status.FAILED), ("M1", Status.FAILED)]  # the hauler was stopped


async def test_bad_orders_fail_before_spawning():
    for bad, message in ((order(miners=["H1"], haulers=["M1"]), "no mining laser"),
                         (order(miners=["M1", "M1"]), "listed twice"),
                         (order(miners=["NOPE"]), "no ship NOPE"),
                         (order(waypoint="X9-OTHER-A1"), "not in X1-TEST")):
        store = StateStore.in_memory()
        final, _ = await run_actor(world(), store, bad)
        assert final.status is Status.FAILED and message in final.last_error
        assert store.children_of(bad.actor_id) == []


def test_request_stop_only_touches_running_miners_and_haulers():
    miner = MinerState(ship="M1", waypoint=AST, good="IRON_ORE", busy_until=None, awaiting_nudge=True)
    request_stop(miner)
    assert miner.stop_requested and not miner.awaiting_nudge
    done = HaulerState(ship="H1", waypoint=AST, contract_id="C1", good="IRON_ORE", destination=A1, status=Status.DONE)
    request_stop(done)
    assert not done.stop_requested
    request_stop(order())  # another kind: ignored


class MiningWorld(FakeServer):
    """
    The crash-replay world. Miners mine until the coordinator stops them, so what they hold at the end depends on how
    a crash shifted the interleaving of the actors (FakeClock advances for every sleeper), not on correctness: their
    cargo is left out of the comparison. Everything else must match: the contract, the credits, the hauler (it leaves
    full, so one trip), every ship's position and fuel.
    """

    def snapshot(self) -> dict:
        snapshot = super().snapshot()
        snapshot["cargo"] = {ship: cargo for ship, cargo in snapshot["cargo"].items() if ship not in ("M1", "M2")}
        return snapshot


def mining_world() -> MiningWorld:
    server = world()
    replay = MiningWorld(clock=server.clock)
    replay.__dict__.update({k: v for k, v in server.__dict__.items() if k != "clock"})
    return replay


@pytest.mark.parametrize("cache", [None, sql_cache], ids=["no-cache", "sql-cache"])
async def test_mining_a_contract_is_crash_safe(cache):
    report = await assert_crash_safe(mining_world, order, cache=cache)
    assert report.scenarios == 2 * report.reference_calls


# --- the job ---------------------------------------------------------------------------------------------------------

def info(symbol: str, mounts: list[str], cargo: int = 8, fuel: int = 100, system: str = "X1-TEST") -> ShipInfo:
    return ShipInfo(symbol=symbol, role="EXCAVATOR", frame="FRAME_DRONE", system=system, waypoint=AST,
                    nav_status="IN_ORBIT", fuel_capacity=fuel, cargo_capacity=cargo, mounts=mounts)


def test_mine_contract_job_starts_only_with_enough_idle_miners_and_haulers():
    ships = {s.symbol: s for s in (info("M1", [LASER]), info("M2", [LASER]), info("H1", [], cargo=40, fuel=400),
                                   info("P1", [], cargo=0, fuel=0))}
    context = JobContext(now=FakeServer().clock.now(), idle_ships=ships)
    job = JOBS.get("mine_contract")
    built = job.build(ships["M2"], {"miners": 2, "haulers": 1, "contract_id": "C1", "poll": 30}, context)
    assert isinstance(built, MineContractState)
    assert (built.miners, built.haulers, built.contract_id, built.poll) == (["M1", "M2"], ["H1"], "C1",
                                                                             timedelta(seconds=30))
    assert job.build(ships["P1"], {}, context) is None  # a probe is neither
    assert job.build(ships["M1"], {"miners": 3}, context) is None  # not enough idle miners
    few = JobContext(now=context.now, idle_ships={k: v for k, v in ships.items() if k != "H1"})
    assert job.build(ships["M1"], {}, few) is None  # no idle hauler
    busy = JobContext(now=context.now, idle_ships=ships, running_states=lambda: [order()])
    assert job.build(ships["M1"], {}, busy) is None  # one contract at a time
    leased = JobContext(now=context.now, idle_ships=ships, leases={"contract:C1": ["x"]})
    assert mine_contract_job(ships["M1"], {"contract_id": "C1"}, leased) is None


def test_mining_error_is_permanent():
    from actors.mining import ContractMiner, MineContract
    assert MineContract.is_permanent(MiningError("x")) and ContractMiner.is_permanent(MiningError("x"))


# --- selling instead of a contract ----------------------------------------------------------------------------------

def add_ore_buyer(server: FakeServer) -> FakeServer:
    server.add_good(A1, "IRON_ORE", type="IMPORT", price=60, volume=10, sell=50, sell_step=1)
    return server


def selling_order() -> MineContractState:
    return order(contract_id=None, sell="IRON_ORE", sell_at=A1, quota=16)


async def test_without_a_contract_the_haulers_sell_until_the_quota_is_sold():
    server = add_ore_buyer(world())
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, selling_order())
    assert final.status is Status.DONE, final.last_error
    assert final.sold == 16 and final.earned == 10 * 50 + 6 * 49  # two sales: tradeVolume 10, price falls by 1
    assert server.credits == 100_000 + final.earned and server.contracts["C1"].accepted is False
    assert server.ships["H1"].cargo == {} and final.stop_reason == "H1 sold the quota of IRON_ORE"


async def test_selling_is_crash_safe():
    report = await assert_crash_safe(lambda: add_ore_buyer(mining_world()), selling_order)
    assert report.scenarios == 2 * report.reference_calls


async def test_selling_needs_a_market_and_a_quota():
    final, _ = await run_actor(world(), StateStore.in_memory(), order(contract_id=None, sell="IRON_ORE"))
    assert final.status is Status.FAILED and "sell_at" in final.last_error
