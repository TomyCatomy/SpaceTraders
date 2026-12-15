"""SupplyConstruction (the construction drop-off), the supply endpoint of the client and the FakeServer, and the
construction write-back into the cache."""
import httpx
import pytest
from support.gate import A1, GATE, SITE, SUPPLY, gate_world

from actors.construction import SupplyConstructionState, SupplyPhase
from harness.crash import assert_crash_safe, make_api, run_actor
from runtime.cache import SqlFetchCache
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore

SHIP = "/my/ships/SHIP-1"


def drop(**kwargs) -> SupplyConstructionState:
    kwargs.setdefault("good", "FAB_MATS")
    return SupplyConstructionState(ship="SHIP-1", site=GATE, **kwargs)


def world(cargo: dict[str, int], at: str = A1, **kwargs):
    server = gate_world(**kwargs)
    server.ships["SHIP-1"].cargo = dict(cargo)
    server.ships["SHIP-1"].location = at
    return server


async def test_travels_to_the_site_docks_and_supplies_what_is_aboard():
    server, store = world({"FAB_MATS": 30, "FOOD": 5}), StateStore.in_memory()
    final, _ = await run_actor(server, store, drop(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert server.calls[:2] == ["GET " + SHIP, "GET " + SITE] and server.calls[-1] == SUPPLY
    assert server.calls[-4:] == ["POST " + SHIP + "/dock", "GET " + SHIP, "GET " + SITE, SUPPLY]  # looks again
    assert final.dropped == 30 and final.cargo == {"FOOD": 5} and (final.required, final.fulfilled) == (60, 50)
    snap = server.snapshot()
    assert snap["construction"][GATE]["FAB_MATS"] == (60, 50) and snap["ships"]["SHIP-1"][:2] == ("DOCKED", GATE)
    cache = SqlFetchCache(store.engine).reader
    assert cache.construction(GATE).value.materials[0].fulfilled == 50  # the supply response, written back
    assert cache.ship("SHIP-1").value.cargo.units == 5


async def test_supplies_only_what_is_still_required_and_within_max_units():
    server = world({"FAB_MATS": 40}, at=GATE)
    final, _ = await run_actor(server, StateStore.in_memory(), drop())
    assert final.dropped == 40 and server.snapshot()["construction"][GATE]["FAB_MATS"] == (60, 60)
    server = world({"FAB_MATS": 40}, at=GATE, fab=(60, 50))
    final, _ = await run_actor(server, StateStore.in_memory(), drop())
    assert final.dropped == 10 and final.cargo == {"FAB_MATS": 30}
    server = world({"FAB_MATS": 40}, at=GATE)
    final, _ = await run_actor(server, StateStore.in_memory(), drop(max_units=12))
    assert (final.target, final.dropped) == (32, 12) and final.cargo == {"FAB_MATS": 28}


async def test_nothing_aboard_or_nothing_required_ends_without_supplying():
    final, calls = await run_actor(world({"FOOD": 3}), StateStore.in_memory(), drop())
    assert final.status is Status.DONE and calls == 1
    server = world({"FAB_MATS": 10}, fab=(60, 60))
    final, _ = await run_actor(server, StateStore.in_memory(), drop())
    assert final.status is Status.DONE and SUPPLY not in server.calls and final.dropped == 0


async def test_a_material_the_site_does_not_need_fails_permanently():
    server = world({"IRON": 10})
    final, _ = await run_actor(server, StateStore.in_memory(), drop(good="IRON"))
    assert final.status is Status.FAILED and final.failed_permanently and "does not need IRON" in final.last_error


async def test_resume_after_a_lost_supply_does_not_supply_twice():
    server, store = world({"FAB_MATS": 30}, at=GATE), StateStore.in_memory()
    state = drop(phase=SupplyPhase.SUPPLY, location=GATE, nav_status="DOCKED", cargo={"FAB_MATS": 30},
                 required=60, fulfilled=20)
    server.ships["SHIP-1"].cargo = {}  # supplied, but the process died before saving it
    server.waypoints[GATE].materials["FAB_MATS"] = (60, 50)
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE and SUPPLY not in server.calls


async def test_drop_off_is_crash_safe():
    report = await assert_crash_safe(lambda: world({"FAB_MATS": 40}), lambda: drop(max_units=25))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 5


def test_it_claims_only_its_ship():
    assert drop().claims() == {ship_lease("SHIP-1")}


@pytest.mark.parametrize("change, code", [
    (lambda s: setattr(s.ships["SHIP-1"], "location", A1), 4802),  # not at the site
    (lambda s: setattr(s.ships["SHIP-1"], "status", "IN_ORBIT"), 4244),  # not docked
    (lambda s: s.ships["SHIP-1"].cargo.update(FAB_MATS=1), 4219),  # holds fewer
    (lambda s: s.waypoints[GATE].materials.update(FAB_MATS=(60, 59)), 4801),  # more than required
])
async def test_the_fake_refuses_supplies_the_real_api_refuses(change, code):
    server = world({"FAB_MATS": 5}, at=GATE)
    change(server)
    with pytest.raises(httpx.HTTPStatusError) as raised:
        await make_api(server.transport()).systems.supply_construction("X1-TEST", GATE, "SHIP-1", "FAB_MATS", 5)
    assert raised.value.response.json()["error"]["code"] == code


async def test_the_client_returns_the_site_and_the_hold():
    server = world({"FAB_MATS": 5, "FOOD": 1}, at=GATE)
    result = await make_api(server.transport()).systems.supply_construction("X1-TEST", GATE, "SHIP-1", "FAB_MATS", 5)
    assert [(m.tradeSymbol, m.fulfilled) for m in result.construction.materials] == [
        ("FAB_MATS", 25), ("ADVANCED_CIRCUITRY", 4)]
    assert not result.construction.isComplete and result.cargo.units == 1
