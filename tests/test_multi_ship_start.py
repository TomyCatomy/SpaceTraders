"""Multi-ship pools: prerequisites, starting pools and adding ships (checks and leases)."""
import pytest
from pydantic import ValidationError
from support.multi_ship import (
    FLEET,
    HAULERS,
    HoldState,
    NoShipState,
    control,
    copies,
    cycle,
    holders,
    pool,
    spin,
    supervisor_for,
)

from actors.cyclical import CyclicalState
from actors.multi_ship import (
    AllocationError,
    CyclicalMultiShipState,
    MultiShipState,
    NotAPool,
    PrerequisitesNotMet,
    ShipAlreadyHeld,
    ShipLeased,
    ShipPrerequisites,
    UnknownShip,
    removal_order,
)
from runtime.leases import ship_lease


def test_prerequisites_name_what_is_missing():
    assert HAULERS.problems(FLEET["H1"]) == []
    assert HAULERS.problems(FLEET["M1"]) == ["role EXCAVATOR not in ['HAULER']"]
    assert HAULERS.problems(FLEET["TINY"]) == ["cargo capacity 0 < 10"]
    miners = ShipPrerequisites(mounts=["MOUNT_MINING_LASER"], can_survey=False, system="X1-TEST")
    assert miners.problems(FLEET["M1"]) == []
    assert miners.problems(FLEET["H1"]) == ["no MOUNT_MINING_LASER mount"]


def test_removal_order_takes_idle_ships_first_then_the_newest():
    s = MultiShipState(template=HoldState(), ships=["A", "B", "C", "D", "E"],
                       running={"A": "a", "C": "c", "E": "e"}, outcomes={"B": "DONE", "D": "FAILED: x"})
    assert removal_order(s) == ["D", "B", "E", "C", "A"]


def test_a_cyclical_pool_takes_only_cyclical_templates():
    CyclicalMultiShipState(template=cycle(), ships=["H1"])
    with pytest.raises(ValidationError):
        CyclicalMultiShipState(template=HoldState(), ships=["H1"])
    stored = CyclicalMultiShipState(template=cycle(), ships=["H1"]).model_dump(mode="json")
    assert isinstance(CyclicalMultiShipState.model_validate(stored).template, CyclicalState)


async def test_start_runs_the_template_on_each_ship_and_leases_them():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2"])
        await spin()
        assert pools.ships(pool_id) == ["H1", "H2"]
        running = copies(supervisor, pool_id)
        assert sorted(running) == ["H1", "H2"]
        assert holders(supervisor, "H1") == [pool_id, running["H1"].actor_id]  # lent to the copy
        assert supervisor.store.leases()[ship_lease("H2")] == sorted([pool_id, running["H2"].actor_id])


async def test_add_ships_starts_copies_at_once_by_id_or_list():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships="H1")
        await spin()
        assert await pools.add_ships(pool_id, "H2") == ["H2"]
        assert await pools.add_ships(pool_id, ["H3", "H4"]) == ["H3", "H4"]
        await spin()
        assert sorted(copies(supervisor, pool_id)) == ["H1", "H2", "H3", "H4"]
        assert pool(supervisor, pool_id).ships == ["H1", "H2", "H3", "H4"]
        assert supervisor.store.get(pool_id).ships == ["H1", "H2", "H3", "H4"]  # saved


async def test_erroneous_adds_and_starts_raise_and_change_nothing():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        other = HoldState(ship="H4")
        supervisor.add(other)  # another actor holds H4
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1"])
        await spin()
        cases = [
            (["NOPE"], UnknownShip),
            (["H2", "NOPE"], UnknownShip),  # all or nothing: H2 is not added either
            (["M1"], PrerequisitesNotMet),
            (["TINY"], PrerequisitesNotMet),
            (["H1"], ShipAlreadyHeld),
            (["H2", "H1"], ShipAlreadyHeld),
            (["H4"], ShipLeased),
            (["H2", "H2"], AllocationError),
        ]
        for ships, error in cases:
            with pytest.raises(error):
                await pools.add_ships(pool_id, ships)
        await spin()
        assert pools.ships(pool_id) == ["H1"]
        assert holders(supervisor, "H2") == [] and holders(supervisor, "H4") == [other.actor_id]
        assert sorted(copies(supervisor, pool_id)) == ["H1"]

        with pytest.raises(NotAPool):
            await pools.add_ships("nobody", "H2")
        with pytest.raises(NotAPool):
            await pools.add_ships(other.actor_id, "H2")  # not a pool
        with pytest.raises(ShipLeased):
            pools.start(HoldState(), ships=["H1"])  # the first pool holds H1
        with pytest.raises(AllocationError):
            pools.start(NoShipState(), ships=["H2"])
        with pytest.raises(AllocationError):
            pools.start(HoldState())  # no ships: it would end at once
        with pytest.raises(AllocationError):
            pools.start_cyclical(HoldState(), ships=["H2"])  # type: ignore[arg-type]
        assert holders(supervisor, "H2") == []
