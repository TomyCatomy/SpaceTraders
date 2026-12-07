from datetime import timedelta

import httpx
import pytest

from actors.contract import ContractState
from actors.cyclical import CyclicalState, Prepare
from actors.deliver import DeliverContractState
from actors.mining import MineGood, MineGoodState, MiningError, can_mine
from actors.multi_step import MultiStepSupplierState, OfferState, ReceiveState
from actors.multi_step.templates import _release
from actors.sequence import SequenceState
from client.errors import PERMANENT_ERROR_CODES, TRANSFER_TARGET_CODES, error_code
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.fleet.survey import Survey
from runtime.cache import SqlFetchCache
from runtime.parts import history
from runtime.state import Status
from runtime.store import StateStore

A1, AST, AST2 = "X1-TEST-A1", "X1-TEST-AST", "X1-TEST-AST2"
LASER = "MOUNT_MINING_LASER_I"  # FakeServer: 4 units per extraction, 60 s cooldown


def world(need: int = 16, hauler_capacity: int = 16, miners: tuple[str, ...] = ("M1", "M2"),
          miner_mounts: tuple[str, ...] = (LASER,), deposits: tuple[str, ...] = ("IRON_ORE",) * 3 + ("QUARTZ_SAND",),
          accepted: bool = True) -> FakeServer:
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


def mine(ship: str = "M1", units: int = 8, **kwargs) -> MineGoodState:
    return MineGoodState(ship=ship, good="IRON_ORE", at=AST, units=units, **kwargs)


def line(units: int = 16, miners: tuple[str, ...] = ("M1", "M2"), haulers: tuple[str, ...] = ("H1",),
         **kwargs) -> MultiStepSupplierState:
    """A mining supply line for C1: the miners extract IRON_ORE at AST, the haulers (if any) carry it to A1."""
    steps = [[CyclicalState(ship=m, task=MineGoodState(good="IRON_ORE", at=AST, units=0)) for m in miners]]
    if haulers:
        steps.append([CyclicalState(ship=h) for h in haulers])
    holds = {m: 8 for m in miners} | {h: 16 for h in haulers}
    return MultiStepSupplierState(good="IRON_ORE", steps=steps, units=units, pipeline=units, holds=holds,
                                  dropoff=DeliverContractState(contract_id="C1", good="IRON_ORE"), **kwargs)


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def children(store: StateStore, parent) -> list:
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


# --- MineGood ------------------------------------------------------------------------------------------------------

async def test_mine_good_extracts_until_it_gained_units_and_jettisons_the_rest():
    server = world(miners=("M1",))
    server.ships["M1"].cargo = {"COPPER_ORE": 2}  # carried before: never jettisoned
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=5))
    assert final.status is Status.DONE, final.last_error
    assert final.gained >= 5 and final.held == server.ships["M1"].cargo["IRON_ORE"]
    assert server.ships["M1"].cargo.get("COPPER_ORE") == 2 and "QUARTZ_SAND" not in server.ships["M1"].cargo
    assert (final.location, final.nav_status) == (AST, "IN_ORBIT")


async def test_mine_good_stops_with_a_full_hold():
    server = world(miners=("M1",), deposits=("IRON_ORE",))
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=50))
    assert final.status is Status.DONE and final.gained == 8 and final.held == 8  # an 8-unit hold


async def test_mine_good_travels_to_the_asteroid_and_needs_a_laser():
    server = world(miners=("M1",))
    server.ships["M1"].location, server.ships["M1"].status = A1, "DOCKED"
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=4))
    assert final.status is Status.DONE, final.last_error
    assert server.ships["M1"].location == AST and final.gained >= 4
    final, _ = await run_actor(world(miners=("M1",), miner_mounts=()), StateStore.in_memory(), mine())
    assert final.status is Status.FAILED and "no mining laser" in final.last_error
    assert MineGood.is_permanent(MiningError("x"))


async def test_mine_good_extracts_with_the_best_survey_and_drops_unusable_ones():
    server = world(miners=("M1",), deposits=("QUARTZ_SAND",))  # without a survey it only finds quartz
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    cache.store_surveys([survey(server, "S-FORGED", ["IRON_ORE"], size="LARGE", handed_out=False),  # best, but 4220
                         survey(server, "S-SMALL", ["IRON_ORE", "IRON_ORE", "QUARTZ_SAND"], size="SMALL"),
                         survey(server, "S-WORSE", ["IRON_ORE", "QUARTZ_SAND"], size="LARGE")], server.clock.now())
    server.ships["M1"].cargo_capacity = 40
    final, _ = await run_actor(server, store, mine(units=16), cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    used = [s for _, _, _, s in server.extractions]
    assert used[:3] == ["S-SMALL"] * 3 and set(used[3:]) == {"S-WORSE"}  # the best valid share first, until exhausted
    assert final.surveys_dropped == 2  # the forged one (4220) and the exhausted one (4224)


async def test_a_miner_with_a_surveyor_surveys_when_no_survey_has_the_good():
    server = world(miners=("M1",), miner_mounts=(LASER, "MOUNT_SURVEYOR_I"))
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=8), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.surveys_made >= 1 and server.calls.index("POST /my/ships/M1/survey") < server.calls.index(
        "POST /my/ships/M1/extract/survey")
    assert not any(" 409" in c for c in server.calls)


@pytest.mark.parametrize("cache", [None, sql_cache], ids=["no-cache", "sql-cache"])
async def test_mine_good_is_crash_safe(cache):
    report = await assert_crash_safe(lambda: world(miners=("M1",)), lambda: mine(units=8), cache=cache)
    assert report.scenarios == 2 * report.reference_calls


# --- MultiStepSupplier -----------------------------------------------------------------------------------------------

async def test_miners_hand_over_to_a_hauler_that_delivers():
    server = world(need=20)
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, line(units=16))
    assert final.status is Status.DONE, final.last_error
    assert (final.acquired, final.dropped, final.left, final.pipeline) == (16, 16, 0, 0)
    assert server.snapshot()["contracts"]["C1"] == (True, False, [16])  # delivered; fulfilling is the consumer's
    mined = sum(units for _, good, units, _ in server.extractions if good == "IRON_ORE")
    held = sum(ship.cargo.get("IRON_ORE", 0) for ship in server.ships.values())
    assert mined == 16 + held == 16  # one batch: each miner mined its share, nothing more
    assert (server.ships["H1"].location, server.ships["H1"].status) == (A1, "DOCKED")
    assert all((server.ships[m].location, server.ships[m].status) == (AST, "IN_ORBIT") for m in ("M1", "M2"))
    legs = children(store, final)
    assert all(isinstance(leg, CyclicalState) and leg.status is Status.DONE for leg in legs)
    dropped = {leg.ship: sum(n.dropped for n in history(leg) if isinstance(n, DeliverContractState)) for leg in legs}
    assert dropped == {"H1": 16, "M1": 0, "M2": 0}
    assert [leg.prepare for leg in legs] == [Prepare.RESET] * 3
    # the supplier transfers (the legs never do): miners offer at the asteroid, the hauler receives there
    assert all(type(leg.task) is SequenceState for leg in legs)
    assert {leg.ship: [n.kind for n in leg.task.steps] for leg in legs} == {
        "M1": ["acquire_mine", "offer_cargo"], "M2": ["acquire_mine", "offer_cargo"], "H1": ["contract_deliver"]}
    assert all(isinstance(leg.start, ReceiveState) for leg in legs if leg.ship == "H1")
    assert sum(c.startswith("POST /my/ships/M") and "/transfer" in c for c in server.calls) >= 2
    assert not any(" 409" in c or "4271" in c for c in server.calls) and store.leases() == {}


async def test_the_cap_is_split_over_the_miners_and_the_hauler_goes_once_they_are_done():
    server = world(need=20, hauler_capacity=40)
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, line(units=8))  # 4 each: the 40-unit hauler is never full
    assert final.status is Status.DONE, final.last_error
    assert final.dropped == 8 and server.snapshot()["contracts"]["C1"] == (True, False, [8])
    assert "receivers:1" in final.released


async def test_a_hauler_is_restarted_for_what_the_miners_still_hold():
    server = world(need=20, hauler_capacity=8)  # the hauler takes 8 of the 16 per cycle
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, line(units=16))
    assert final.status is Status.DONE, final.last_error
    assert (final.dropped, final.left) == (16, 0) and server.snapshot()["contracts"]["C1"] == (True, False, [16])
    hauls = [leg for leg in children(store, final) if leg.ship == "H1"]
    assert len(hauls) == 2 and all(leg.ran_task for leg in hauls)


async def test_what_the_drop_off_does_not_take_is_left_aboard():
    server = world(need=8, hauler_capacity=8)  # the contract takes 8 of the 16
    final, _ = await run_actor(server, StateStore.in_memory(), line(units=16))
    assert final.status is Status.DONE, final.last_error
    assert (final.dropped, final.left, final.pipeline) == (8, 8, 0)
    assert sum(ship.cargo.get("IRON_ORE", 0) for ship in server.ships.values()) == 8


async def test_without_haulers_the_miners_deliver_themselves():
    server = world(need=20)
    final, _ = await run_actor(server, StateStore.in_memory(), line(units=10, haulers=()))
    assert final.status is Status.DONE, final.last_error
    # 5 each, mined 4 at a time: each miner gains 8 and delivers it all (the term still needs it)
    assert final.dropped == 16 and server.snapshot()["contracts"]["C1"] == (True, False, [16])


async def test_a_failed_leg_fails_the_batch_when_nothing_was_delivered():
    server = world(miners=("M1",), miner_mounts=())
    final, _ = await run_actor(server, StateStore.in_memory(), line(units=8, miners=("M1",)))
    assert final.status is Status.FAILED and "no mining laser" in final.last_error


def test_line_validation_and_the_default_meeting_point():
    assert line().meet == [AST]
    with pytest.raises(ValueError, match="first-step leg"):
        MultiStepSupplierState(good="IRON_ORE", steps=[[CyclicalState(ship="H1")]])
    with pytest.raises(ValueError, match="only first-step"):
        MultiStepSupplierState(good="IRON_ORE", steps=[[CyclicalState(ship="M1", task=mine())],
                                                       [CyclicalState(ship="H1", task=mine("H1"))]])
    with pytest.raises(ValueError, match="two legs"):
        line(miners=("M1", "M1"))
    assert line().capacity({"M1": 8, "M2": 8, "H1": 12}) == 12


def test_releases_only_touch_running_stand_by_nodes():
    waiting = ReceiveState(ship="H1", good="IRON_ORE", at=AST, awaiting_nudge=True, busy_until=server_now())
    _release(waiting)
    assert waiting.released and not waiting.awaiting_nudge and waiting.busy_until is None
    done = OfferState(ship="M1", status=Status.DONE)
    _release(done)
    assert not done.released
    _release(mine())  # another kind: ignored
    assert ReceiveState(ship="H1", held=3, released=True).over() and not ReceiveState(ship="H1").over()
    assert OfferState(ship="M1", held=0).over() and not OfferState(ship="M1", held=2).over()


def server_now():
    return FakeServer().clock.now()


class MiningWorld(FakeServer):
    """
    The crash-replay world. FakeClock jumps for every sleeper, so a crash can shift how the miners' extractions
    interleave with the hauler's waits: which miner hands over first, and so what is left aboard which miner, may
    differ. Everything else must match: the contract, the credits, the hauler, every ship's position and fuel.
    """

    def snapshot(self) -> dict:
        snapshot = super().snapshot()
        snapshot["cargo"] = {ship: cargo for ship, cargo in snapshot["cargo"].items() if ship not in ("M1", "M2")}
        return snapshot


def mining_world(**kwargs) -> MiningWorld:
    server = world(**kwargs)
    replay = MiningWorld(clock=server.clock)
    replay.__dict__.update({k: v for k, v in server.__dict__.items() if k != "clock"})
    return replay


@pytest.mark.parametrize("cache", [None, sql_cache], ids=["no-cache", "sql-cache"])
async def test_a_supply_line_is_crash_safe(cache):
    report = await assert_crash_safe(lambda: mining_world(need=20), lambda: line(units=16), cache=cache)
    assert report.scenarios == 2 * report.reference_calls


# --- with FulfillContract ------------------------------------------------------------------------------------------

async def test_a_mining_line_fulfils_a_contract_in_batches():
    server = world(need=24)
    store = StateStore.in_memory()
    template = line(units=0)
    final, _ = await run_actor(server, store, ContractState(contract_id="C1", suppliers=[template]))
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and final.delivered == 24
    assert final.spawned_batches == 2  # a hold of 16, then 8


async def test_a_mining_contract_is_crash_safe():
    report = await assert_crash_safe(lambda: mining_world(need=24),
                                     lambda: ContractState(contract_id="C1", suppliers=[line(units=0)]))
    assert report.scenarios == 2 * report.reference_calls


def test_a_cut_is_forwarded_to_the_first_steps_running_acquisitions():
    from actors.multi_step.adjust import _cuts
    from actors.supply import cut_supply
    supplier = line(units=16, phase="COLLECT", legs=[["L1", "L2"], ["L3"]], caps={"L1": 8, "L2": 8})
    cut_supply(6)(supplier)
    assert supplier.units == 6 and supplier.cut_pending and supplier.pipeline == 6

    def leg(ship: str, held: int) -> CyclicalState:  # running its task, mining
        task = SequenceState(ship=ship, steps=[mine(ship, units=8)], sub=mine(ship, units=8, start_held=0, held=held))
        return CyclicalState(ship=ship, phase="DONE_TASK", task=task.model_copy(update={"sub": None}), sub=task)

    class Supervisor:  # L1 has gained 4 so far, L2 nothing
        live = {"L1": leg("M1", 4), "L2": leg("M2", 0)}

        def get(self, actor_id):
            return self.live[actor_id]

    class Ctx:
        supervisor = Supervisor()
    changes = _cuts(supplier, Ctx())
    assert [leg for leg, _ in changes] == ["L1", "L2"] and supplier.caps == {"L1": 6, "L2": 0}  # 4 gained + 2 more = 6
    for leg, change in changes:
        change(Supervisor.live[leg])
    assert [Supervisor.live[leg].sub.sub.units for leg in ("L1", "L2")] == [6, 0]  # the running acquisitions
