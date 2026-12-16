"""The members protocol, for every operation kind: add, remove, finish_task, move, prerequisites, claims equal
members, handover receivers and a restart. States are built paused (no step runs, no request is made)."""
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from support.multi_ship import FLEET, HAULERS, HoldState, cycle, supervisor_for

from actors.build_gate import BuildGateState
from actors.contract import Batch, ContractState
from actors.contract.progress import _release_leaving as release_leaving
from actors.contract_plan import ContractPlanState
from actors.dispatcher.receivers import receiver_label
from actors.explore import ExploreState
from actors.extraction import ExtractionState, SiteSpec
from actors.members import MembersControl
from actors.multi_ship import (
    AllocationError,
    CyclicalMultiShipState,
    MultiShipState,
    PrerequisitesNotMet,
    ShipAlreadyHeld,
    ShipLeased,
    ShipNotHeld,
    UnknownShip,
)
from actors.operations import kind_info, operation_kind
from actors.scout import ScoutProbeState
from actors.supply import DirectTradeSupplierState
from actors.supply_market import SupplyPlanState
from runtime.leases import SHIP_PREFIX, ship_lease
from runtime.state import BaseState, HandActor
from runtime.state.members import ReceiverRefuses, RoleNotLive

AST = "X1-TEST-AST"


@dataclass
class Kind:
    name: str
    build: Callable[[], BaseState]
    role: str | None  # the role a joining ship takes (None: the only one)
    present: str  # a ship the state starts with, which may leave
    site: str | None = None
    label: str = "operation"
    unfit: str | None = None  # a ship the role's prerequisites refuse
    leaves_later: bool = False  # a removed ship leaves after its cycle, in the actor's next step


KINDS = [
    Kind("pool", lambda: MultiShipState(template=HoldState(), prerequisites=HAULERS, ships=["H1"], paused=True),
         None, "H1", label="pool", unfit="M1"),
    Kind("cyclical pool", lambda: CyclicalMultiShipState(template=cycle(), prerequisites=HAULERS, ships=["H1"],
                                                         paused=True), None, "H1", label="pool", unfit="TINY"),
    Kind("extraction", lambda: ExtractionState(sites=[SiteSpec(waypoint=AST, extractors=["H1"], want_store=False)],
                                               paused=True), "extractor", "H1", AST, label="extraction",
         leaves_later=True),
    Kind("contract", lambda: ContractPlanState(ship="H2", buyers=["H1"], paused=True), "buyer", "H1", unfit="TINY"),
    Kind("supply market", lambda: SupplyPlanState(ship="H2", buyers=["H1"], market="X1-TEST-D4", good="IRON_ORE",
                                                  units=50, paused=True), "buyer", "H1", unfit="TINY"),
    Kind("gate", lambda: BuildGateState(ship=None, system="X1-TEST", gate="X1-TEST-I59", buyers=["H1"], paused=True),
         "buyer", "H1", unfit="TINY"),
    Kind("explore", lambda: ExploreState(probes=["H1"], paused=True), "probe", "H1"),
]
ids = [k.name for k in KINDS]
NEW = "H3"


@pytest.fixture(params=KINDS, ids=ids)
async def world(request):
    kind: Kind = request.param
    async with supervisor_for() as supervisor:
        state = kind.build()
        supervisor.add(state)
        yield kind, supervisor, state.actor_id, MembersControl(supervisor, lambda: FLEET)


def ships_of(supervisor, actor_id) -> set[str]:
    return {m.ship for m in supervisor.get(actor_id).members()}


def claimed(supervisor, actor_id) -> set[str]:
    return {c.removeprefix(SHIP_PREFIX) for c in supervisor.get(actor_id).tree_claims() if c.startswith(SHIP_PREFIX)}


async def test_claims_equal_members_before_and_after_a_change(world):
    kind, supervisor, actor_id, control = world
    assert ships_of(supervisor, actor_id) == claimed(supervisor, actor_id) >= {kind.present}
    await control.add(actor_id, kind.role, [NEW], site=kind.site)
    assert ships_of(supervisor, actor_id) == claimed(supervisor, actor_id) >= {kind.present, NEW}
    assert supervisor.leases.holders(ship_lease(NEW)) == [actor_id]
    await control.remove(actor_id, ships=[kind.present])
    assert ships_of(supervisor, actor_id) == claimed(supervisor, actor_id) >= {NEW}
    assert (supervisor.leases.holders(ship_lease(kind.present)) == []) is not kind.leaves_later


async def test_a_joining_ship_gets_its_role_and_site(world):
    kind, supervisor, actor_id, control = world
    await control.add(actor_id, kind.role, [NEW], site=kind.site)
    [member] = [m for m in supervisor.get(actor_id).members() if m.ship == NEW]
    assert member.role in supervisor.get(actor_id).roles() and member.site == kind.site and not member.lent


async def test_a_refused_add_changes_nothing(world):
    kind, supervisor, actor_id, control = world
    supervisor.leases.lease("other", None, {ship_lease("H4")})
    before = (ships_of(supervisor, actor_id), supervisor.leases.snapshot())
    for ship, error in [(kind.present, ShipAlreadyHeld), ("H4", ShipLeased), ("NOPE", UnknownShip)]:
        with pytest.raises(error):
            await control.add(actor_id, kind.role, [ship], site=kind.site)
    with pytest.raises(AllocationError):
        await control.add(actor_id, "no-such-role", [NEW], site=kind.site)
    assert (ships_of(supervisor, actor_id), supervisor.leases.snapshot()) == before


async def test_prerequisites_are_checked_before_anything_changes(world):
    kind, supervisor, actor_id, control = world
    if kind.unfit is None:
        pytest.skip("any ship will do")
    with pytest.raises(PrerequisitesNotMet):
        await control.add(actor_id, kind.role, [kind.unfit], site=kind.site)
    with pytest.raises(PrerequisitesNotMet):
        control.check_add(actor_id, kind.role, [kind.unfit], site=kind.site, fleet=FLEET)
    assert kind.unfit not in ships_of(supervisor, actor_id)


async def test_removing_frees_the_ship_and_refuses_strangers(world):
    kind, supervisor, actor_id, control = world
    with pytest.raises(ShipNotHeld):
        await control.remove(actor_id, ships=["H4"])
    removal = await control.remove(actor_id, ships=[kind.present])
    assert removal.removed == [kind.present]
    if kind.leaves_later:  # an extraction's ship finishes its cycle, then leaves in the next step
        assert supervisor.get(actor_id).leaving == {kind.present: None}
        assert removal.finishing == []
    else:
        assert kind.present not in ships_of(supervisor, actor_id)
    assert supervisor.get(actor_id) is not None and not supervisor.get(actor_id).finished


async def test_removing_by_count_takes_the_newest_first(world):
    kind, supervisor, actor_id, control = world
    if kind.name == "extraction":
        with pytest.raises(AllocationError):
            await control.remove(actor_id, count=1)
        return
    await control.add(actor_id, kind.role, [NEW], site=kind.site)
    assert control.pick(actor_id, count=1) == [NEW]
    removal = await control.remove(actor_id, count=1)
    assert len(removal.removed) == 1 and removal.removed[0] not in ships_of(supervisor, actor_id)


async def test_finish_task_is_for_cyclical_pools_and_ignored_elsewhere(world):
    kind, supervisor, actor_id, control = world
    if kind.name == "pool":
        with pytest.raises(AllocationError):
            await control.remove(actor_id, ships=["H1"], finish_task=True)
        assert ships_of(supervisor, actor_id) == {"H1"}
    else:
        assert (await control.remove(actor_id, ships=[kind.present], finish_task=True)).removed == [kind.present]


async def test_only_an_operation_with_sites_moves_ships(world):
    kind, supervisor, actor_id, control = world
    if kind.name != "extraction":
        with pytest.raises(RoleNotLive):
            await control.move(actor_id, ["H1"], "X1-TEST-B1")
        return
    await control.move(actor_id, ["H1"], "X1-TEST-B1")
    state = supervisor.get(actor_id)
    assert state.leaving == {"H1": "X1-TEST-B1"} and state.site_of("X1-TEST-B1") is not None
    assert ships_of(supervisor, actor_id) == claimed(supervisor, actor_id) == {"H1"}  # leaves after its cycle


async def test_a_handover_receiver_is_resolved_through_the_protocol(world):
    kind, supervisor, actor_id, control = world
    assert receiver_label(HandActor(actor=actor_id, role=kind.role, site=kind.site), supervisor) == kind.label
    with pytest.raises(AllocationError):
        receiver_label(HandActor(actor=actor_id, role="no-such-role", site=kind.site), supervisor)
    plain = HoldState(ship="H4", paused=True)  # an actor that takes no ships
    supervisor.add(plain)
    with pytest.raises(ReceiverRefuses):
        receiver_label(HandActor(actor=plain.actor_id), supervisor)


async def test_a_restart_keeps_members_roles_and_leases(world):
    kind, supervisor, actor_id, control = world
    await control.add(actor_id, kind.role, [NEW], site=kind.site)
    await control.remove(actor_id, ships=[kind.present])
    expected = ({(m.ship, m.role, m.site) for m in supervisor.get(actor_id).members()},
                supervisor.leases.snapshot())
    store = supervisor.store
    async with supervisor_for(store) as again:
        again.resume_all()
        state = again.get(actor_id)
        assert {(m.ship, m.role, m.site) for m in state.members()} == expected[0]
        assert again.leases.snapshot() == expected[1] and claimed(again, actor_id) == ships_of(again, actor_id)


def test_the_kind_table_agrees_with_the_states_roles():
    states = [k.build() for k in KINDS if k.name not in ("pool", "cyclical pool")]
    for state in states:
        table = {name: info.live for name, info in kind_info(operation_kind(state)).roles.items()}
        assert {name: spec.live for name, spec in state.roles().items()} == table, state.kind
    pool = MultiShipState(template=ScoutProbeState(ship="", system="X1-TEST", markets=[]), ships=["H1"])
    assert list(pool.roles()) == list(kind_info(operation_kind(pool)).roles) == ["probe"]
    assert [m.role for m in pool.members()] == ["probe"]


async def test_a_pool_that_lent_a_ship_shows_it_as_lent(world):
    kind, supervisor, actor_id, control = world
    if not kind.name.endswith("pool"):
        pytest.skip("only pools lend")
    await control.add(actor_id, None, [NEW])
    await control.remove(actor_id, ships=[NEW], lend=True)
    assert [(m.ship, m.lent) for m in supervisor.get(actor_id).members()] == [("H1", False), (NEW, True)]
    assert NEW not in claimed(supervisor, actor_id)


@pytest.mark.parametrize("supply", [False, True], ids=["contract", "supply market"])
async def test_a_buyer_may_leave_the_running_haul_and_goes_after_its_batch(supply):
    suppliers = [DirectTradeSupplierState(good="IRON_ORE", ship=ship, market="X1-TEST-S1") for ship in ("H2", "H1")]
    order = dict(market="X1-TEST-D4", good="IRON_ORE", units=5)
    if supply:
        haul = SupplyPlanState(ship="H2", **order).haul_state(suppliers)
    else:
        haul = ContractState(contract_id="C1", suppliers=suppliers)
    haul.batches = {"b1": Batch(supplier=1, good="IRON_ORE")}  # H1 is buying
    async with supervisor_for() as supervisor:
        state = SupplyPlanState(ship="H2", buyers=["H1"], paused=True, sub=haul, **order) if supply else \
            ContractPlanState(ship="H2", buyers=["H1"], paused=True, sub=haul)
        supervisor.add(state)
        removal = await MembersControl(supervisor, lambda: FLEET).remove(state.actor_id, ships=["H1"])
        assert (removal.removed, removal.finishing) == (["H1"], ["H1"])
        assert ships_of(supervisor, state.actor_id) == claimed(supervisor, state.actor_id) == {"H1", "H2"}
        haul = supervisor.get(state.actor_id).sub
        haul.batches.clear()  # the batch was taken over
        release_leaving(haul)
        assert claimed(supervisor, state.actor_id) == {"H2"} and haul.gone == ["H1"]
