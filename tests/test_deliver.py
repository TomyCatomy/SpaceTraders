from actors.deliver import DeliverContractState, DeliverPhase, deliver_job
from actors.jobs import JOBS, ShipInfo
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore

SHIP = "/my/ships/SHIP-1"
WAYPOINTS = "/systems/X1-TEST/waypoints"
CONTRACT = "/my/contracts/C1"
DELIVER = "POST " + CONTRACT + "/deliver"


def travel_calls(dest: str, start_docked: bool = True) -> list[str]:
    """A direct TravelTo trip (read ship, waypoints, the destination's market, (orbit), navigate, dock), then the
    drop-off's own read of the ship."""
    return ["GET " + SHIP, "GET " + WAYPOINTS, f"GET {WAYPOINTS}/{dest}/market",
            *(["POST " + SHIP + "/orbit"] if start_docked else []),
            "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "GET " + SHIP, "GET " + CONTRACT]


def world(cargo: dict[str, int] | None = None, at: str = "X1-TEST-A1", iron: int = 30, **contract) -> FakeServer:
    """A1 (start) -- D4 (60, 0) takes `iron` IRON_ORE (contract C1, accepted). Every waypoint sells fuel. SHIP-1
    (40-unit hold) is docked at `at` holding `cargo`."""
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-D4", 60, 0)
    server.add_ship("SHIP-1", at)
    server.ships["SHIP-1"].cargo = dict(cargo or {})
    contract.setdefault("accepted", True)
    server.contract("C1", ("IRON_ORE", "X1-TEST-D4", iron), **contract)
    return server


def drop(**kwargs) -> DeliverContractState:
    kwargs.setdefault("good", "IRON_ORE")
    return DeliverContractState(ship="SHIP-1", contract_id="C1", **kwargs)


async def run(server: FakeServer, state: DeliverContractState) -> DeliverContractState:
    final, calls = await run_actor(server, StateStore.in_memory(), state)
    assert calls == len(server.calls)
    return final


async def test_travels_to_the_destination_and_delivers_the_good_on_board():
    server = world(cargo={"IRON_ORE": 30, "FOOD": 5})
    final = await run(server, drop())
    assert final.status is Status.DONE, final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT, *travel_calls("X1-TEST-D4"), DELIVER]
    assert final.dropped == 30 and final.cargo == {"FOOD": 5}
    snap = server.snapshot()
    assert snap["contracts"] == {"C1": (True, False, [30])}  # delivered, not fulfilled: that is the consumer's call
    assert snap["ships"]["SHIP-1"][:2] == ("DOCKED", "X1-TEST-D4")


async def test_already_docked_at_the_destination_delivers_without_travelling():
    server = world(cargo={"IRON_ORE": 30}, at="X1-TEST-D4")
    final = await run(server, drop())
    assert final.status is Status.DONE, final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT, DELIVER]


async def test_delivers_only_what_the_terms_still_need_and_the_ship_holds():
    server = world(cargo={"IRON_ORE": 40})
    server.contracts["C1"].terms[0].fulfilled = 25
    final = await run(server, drop())
    assert final.dropped == 5 and final.cargo == {"IRON_ORE": 35}
    server = world(cargo={"IRON_ORE": 12})
    final = await run(server, drop())
    assert final.dropped == 12 and server.snapshot()["contracts"]["C1"] == (True, False, [12])


async def test_max_units_caps_the_delivery_from_the_first_read():
    server = world(cargo={"IRON_ORE": 30})
    server.contracts["C1"].terms[0].fulfilled = 5
    final = await run(server, drop(max_units=12))
    assert final.status is Status.DONE, final.last_error
    assert final.target == 17 and final.dropped == 12
    assert server.snapshot()["cargo"]["SHIP-1"] == [("IRON_ORE", 18)]


async def test_nothing_to_deliver_is_done_after_reading():
    server = world(cargo={"FOOD": 10})
    final = await run(server, drop())
    assert final.status is Status.DONE and server.calls == ["GET " + SHIP, "GET " + CONTRACT]


async def test_contracts_it_cannot_deliver_to_fail_permanently():
    for change, message in ((lambda c: setattr(c, "type", "TRANSPORT"), "only PROCUREMENT"),
                            (lambda c: setattr(c, "accepted", False), "is not accepted")):
        server = world(cargo={"IRON_ORE": 10})
        change(server.contracts["C1"])
        final = await run(server, drop())
        assert final.status is Status.FAILED and final.failed_permanently and message in final.last_error
        assert DELIVER not in server.calls
    final = await run(world(cargo={"GOLD_ORE": 10}), drop(good="GOLD_ORE"))
    assert final.status is Status.FAILED and "does not ask for GOLD_ORE" in final.last_error


async def test_resume_after_a_lost_capped_delivery_keeps_the_cap():
    server, store = world(cargo={"IRON_ORE": 30}, at="X1-TEST-D4"), StateStore.in_memory()
    contract = await make_api(server.transport()).contracts.get_contract("C1")
    state = drop(phase=DeliverPhase.DELIVER, location="X1-TEST-D4", nav_status="DOCKED", cargo={"IRON_ORE": 30},
                 terms=contract.terms.deliver, max_units=12, target=12)
    server.ships["SHIP-1"].cargo = {"IRON_ORE": 18}  # 12 delivered, but the process died before saving it
    server.contracts["C1"].terms[0].fulfilled = 12
    server.calls.clear()
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert DELIVER not in server.calls and server.snapshot()["contracts"]["C1"] == (True, False, [12])


async def test_drop_off_is_crash_safe():
    report = await assert_crash_safe(lambda: world(cargo={"IRON_ORE": 40}), lambda: drop(max_units=25))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 10


def test_it_claims_only_its_ship():
    assert drop().tree_claims() == {"ship:SHIP-1"}  # the consumer holds the contract; drop-offs deliver side by side


def ship_info(cargo_units: int = 30) -> ShipInfo:
    return ShipInfo(symbol="SHIP-1", role="HAULER", frame="FRAME_FRIGATE", system="X1-TEST", waypoint="X1-TEST-A1",
                    nav_status="DOCKED", cargo_units=cargo_units, cargo_capacity=40)


async def test_deliver_job():
    assert JOBS.get("deliver").factory is deliver_job
    assert deliver_job(ship_info(), {"contract_id": "C1"}) is None  # no good
    assert deliver_job(ship_info(cargo_units=0), {"contract_id": "C1", "good": "IRON_ORE"}) is None
    server = world(cargo={"IRON_ORE": 30})
    final = await run(server, deliver_job(ship_info(), {"contract_id": "C1", "good": "IRON_ORE"}))
    assert final.status is Status.DONE and server.snapshot()["contracts"]["C1"] == (True, False, [30])
