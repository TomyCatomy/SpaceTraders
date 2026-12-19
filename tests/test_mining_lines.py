"""Mining supply lines: miners handing over to haulers, contracts, cuts."""
import pytest
from support.mining import A1, AST, mine, sql_cache, world

from actors.contract import ContractState
from actors.cyclical import CyclicalState, Prepare
from actors.deliver import DeliverContractState
from actors.mining import MineGoodState
from actors.multi_step import MultiStepSupplierState, OfferState, ReceiveState
from actors.multi_step.templates import _release
from actors.sequence import SequenceState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.parts import history
from runtime.state import Status
from runtime.store import StateStore


def line(units: int = 16, miners: tuple[str, ...] = ("M1", "M2"), haulers: tuple[str, ...] = ("H1",),
         **kwargs) -> MultiStepSupplierState:
    """A mining supply line for C1: the miners extract IRON_ORE at AST, the haulers (if any) carry it to A1."""
    steps = [[CyclicalState(ship=m, task=MineGoodState(good="IRON_ORE", at=AST, units=0)) for m in miners]]
    if haulers:
        steps.append([CyclicalState(ship=h) for h in haulers])
    holds = {m: 8 for m in miners} | {h: 16 for h in haulers}
    return MultiStepSupplierState(good="IRON_ORE", steps=steps, units=units, pipeline=units, holds=holds,
                                  dropoff=DeliverContractState(contract_id="C1", good="IRON_ORE"), **kwargs)


def children(store: StateStore, parent) -> list:
    return [store.get(c) for c in store.children_of(parent.actor_id)]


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


@pytest.mark.slow
@pytest.mark.parametrize("cache", [None, sql_cache], ids=["no-cache", "sql-cache"])
async def test_a_supply_line_is_crash_safe(cache):
    report = await assert_crash_safe(lambda: mining_world(need=20), lambda: line(units=16), cache=cache)
    assert report.scenarios == report.expected_scenarios


async def test_a_mining_line_fulfils_a_contract_in_batches():
    server = world(need=24)
    store = StateStore.in_memory()
    template = line(units=0)
    final, _ = await run_actor(server, store, ContractState(contract_id="C1", suppliers=[template]))
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and final.delivered == 24
    assert final.spawned_batches == 2  # a hold of 16, then 8


@pytest.mark.slow
async def test_a_mining_contract_is_crash_safe():
    report = await assert_crash_safe(lambda: mining_world(need=24),
                                     lambda: ContractState(contract_id="C1", suppliers=[line(units=0)]))
    assert report.scenarios == report.expected_scenarios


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
