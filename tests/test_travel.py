import asyncio

import httpx
import pytest

from actors.navigate import NavigateState
from actors.routing import Hop, travel_seconds
from actors.travel import MAX_HOP_FAILURES, TravelPhase, TravelState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.leases import LeaseConflict
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

SHIP = "/my/ships/SHIP-1"
WAYPOINTS = "/systems/X1-TEST/waypoints"


def world(status: str = "DOCKED", fuel: int = 100, capacity: int = 100, fillers: int = 0) -> FakeServer:
    """
    A1 (start, sells fuel) -- 140 -- D4 (destination, no market): too far for a 100 tank.
    N3 sits on the straight line but its market only imports FUEL; B2 is a detour that sells it (as an export).
    G6, just past D4, sells fuel: D4's escape reserve is 10, so arriving there with 15 is fine. E5 is 375 from fuel.
    """
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 60, 30, fuel_listed_as="exports")
    server.add_waypoint("X1-TEST-N3", 70, 0, sells_fuel=False, marketplace=True)
    server.add_waypoint("X1-TEST-D4", 140, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-E5", 0, 400, sells_fuel=False)
    server.add_waypoint("X1-TEST-G6", 150, 0)
    for i in range(fillers):  # far away, no market: only make the waypoint list longer
        server.add_waypoint(f"X1-TEST-F{i}", 1000 + i, 1000, sells_fuel=False)
    server.add_ship("SHIP-1", "X1-TEST-A1", status=status, fuel=fuel, fuel_capacity=capacity)
    return server


def travel(dest: str = "X1-TEST-D4", **kwargs) -> TravelState:
    return TravelState(ship="SHIP-1", dest=dest, **kwargs)


def market(waypoint: str) -> str:
    return "GET " + WAYPOINTS + f"/X1-TEST-{waypoint}/market"


# Markets are read nearest the destination (D4) first.
GATHER = ["GET " + SHIP, "GET " + WAYPOINTS, market("G6"), market("N3"), market("B2"), market("A1")]


async def test_multi_hop_trip_refuels_where_fuel_is_sold():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert final.fuel_stations == ["X1-TEST-G6", "X1-TEST-B2", "X1-TEST-A1"]  # N3 only imports FUEL
    assert final.arrival_fuel == 15  # D4's escape reserve is 10
    assert final.hops == [Hop(waypoint="X1-TEST-B2", refuel=True, fuel=67, seconds=travel_seconds(67.08, 30)),
                          Hop(waypoint="X1-TEST-D4", fuel=85, seconds=travel_seconds(85.44, 30))]
    assert final.cursor == 2 and final.sub is None
    assert server.calls == GATHER + [
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel",
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 100 - 85)
    assert calls == len(server.calls)


async def test_flight_time_matches_the_plan():
    server = world()
    start = server.clock.now()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dock=False))
    elapsed = (server.clock.now() - start).total_seconds()
    assert final.planned_seconds == sum(h.seconds for h in final.hops)
    assert final.planned_seconds <= elapsed <= final.planned_seconds + 2 * 1.5  # plus the wait margin per hop
    assert server.calls[-1] == "POST " + SHIP + "/navigate"  # dock=False: stays in orbit at the destination
    assert server.snapshot()["ships"]["SHIP-1"][0] == "IN_ORBIT"


async def test_in_range_destination_without_the_reserve_needs_no_markets():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-N3", dock=False,
                                                                       keep_escape_fuel=False))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("IN_ORBIT", "X1-TEST-N3", 30)  # 32 from fuel: stranded


async def test_destination_selling_fuel_reads_only_its_own_market():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-B2", dock=False))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, market("B2"), "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate"]


async def test_reads_markets_nearest_the_destination_until_fuel_is_in_reach():
    server = world(fuel=200, capacity=200)  # arrives at N3 with 130; B2 (32 from N3) sells fuel
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-N3", dock=False))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, market("N3"), market("B2"), "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate"]
    assert final.arrival_fuel == 130 and not final.markets_read and final.market_cursor == 2


async def test_escape_reserve_forces_an_earlier_refuel():
    # Direct, the ship would reach N3 with 30 fuel, 2 short of the 32 to B2, the nearest fuel: it refuels there first.
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-N3"))
    assert final.status is Status.DONE, final.last_error
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", True, "CRUISE"),
                                                                     ("X1-TEST-N3", False, "CRUISE")]
    assert server.calls[:6] == ["GET " + SHIP, "GET " + WAYPOINTS, market("N3"), market("B2"), market("A1"),
                                market("G6")]  # none within 30 of N3 sells fuel: read them all
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-N3", 100 - 32)


async def test_escape_reserve_can_make_the_last_hop_drift():
    # Without G6, D4's nearest fuel is B2, 85 away: cruising there leaves 15. Drifting the last hop (1 fuel) keeps 99.
    server = world()
    del server.waypoints["X1-TEST-G6"]
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", True, "CRUISE"),
                                                                     ("X1-TEST-D4", False, "DRIFT")]
    assert final.hops[1].seconds == travel_seconds(85.44, 30, "DRIFT")
    assert server.calls[-4:] == ["POST " + SHIP + "/orbit", "PATCH " + SHIP + "/nav", "POST " + SHIP + "/navigate",
                                 "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 99)
    assert server.snapshot()["flight_modes"]["SHIP-1"] == "DRIFT"  # left so; the next NavigateTo hop sets its mode


async def test_without_drift_an_unkeepable_reserve_has_no_route():
    server = world()
    del server.waypoints["X1-TEST-G6"]
    final, _ = await run_actor(server, StateStore.in_memory(), travel(allow_drift=False))
    assert final.status is Status.FAILED and "NoRouteError" in final.last_error
    assert "keeping 85 fuel" in final.last_error
    assert not any(c.startswith("POST") for c in server.calls)


async def test_refuels_before_leaving_when_the_tank_is_low():
    server = world(fuel=30)
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert [h.waypoint for h in final.hops][:2] == ["X1-TEST-A1", "X1-TEST-B2"] and final.hops[0].refuel
    assert server.calls[len(GATHER)] == "POST " + SHIP + "/refuel"  # already docked at A1: no dock call
    assert server.snapshot()["ships"]["SHIP-1"][1] == "X1-TEST-D4"


async def test_destination_too_far_from_fuel_fails_permanently_without_moving():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5"))
    assert final.status is Status.FAILED
    assert "NoRouteError" in final.last_error and final.failures == 1
    assert "375 fuel from the nearest fuel station" in final.last_error
    assert server.calls[:2] == GATHER[:2] and sorted(server.calls) == sorted(GATHER)  # no retries, no movement


async def test_one_way_trip_drifts_where_cruise_cannot_reach():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5", keep_escape_fuel=False))
    assert final.status is Status.DONE, final.last_error
    # Too far from fuel to cruise there: it cruises to B2 (fuel to spare, no refuel needed), the nearest waypoint to
    # E5 in reach, then drifts the rest, which drifts least (375 rather than 400 units).
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", False, "CRUISE"),
                                                                     ("X1-TEST-E5", False, "DRIFT")]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-E5", 100 - 67 - 1)


async def test_unreachable_without_drift_fails_permanently():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5", keep_escape_fuel=False,
                                                                       allow_drift=False))
    assert final.status is Status.FAILED and "out of reach" in final.last_error


def stranded() -> FakeServer:
    """The live incident in miniature: the ship sits at E5 with 5 fuel, 375 from the nearest fuel (B2)."""
    server = world()
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].fuel = "X1-TEST-E5", 5
    return server


async def test_stranded_ship_drifts_to_fuel_and_cruises_on():
    server = stranded()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-A1"))
    assert final.status is Status.DONE, final.last_error
    # Drifting to B2 (375) and cruising on beats drifting the 400 to A1 directly: least DRIFT time first.
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", True, "DRIFT"),
                                                                     ("X1-TEST-A1", False, "CRUISE")]
    assert server.calls.count("PATCH " + SHIP + "/nav") == 2  # DRIFT, then CRUISE again
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-A1", 100 - 67)  # refuelled at B2
    assert server.snapshot()["flight_modes"]["SHIP-1"] == "CRUISE"


async def test_stranded_drift_trip_is_crash_safe():
    report = await assert_crash_safe(stranded, lambda: travel(dest="X1-TEST-A1"))
    assert report.reference_calls >= 10


async def test_escape_drift_trip_is_crash_safe():
    def no_g6() -> FakeServer:
        server = world()
        del server.waypoints["X1-TEST-G6"]
        return server
    await assert_crash_safe(no_g6, travel)


async def test_unknown_or_foreign_destination_fails_permanently():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-ZZ"))
    assert final.status is Status.FAILED and "not a waypoint" in final.last_error
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-OTHER-A1"))
    assert final.status is Status.FAILED and "not in the ship's system" in final.last_error


async def test_probe_flies_direct_without_fuel():
    server = world(fuel=0, capacity=0)
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5"))
    assert final.status is Status.DONE, final.last_error
    assert [h.waypoint for h in final.hops] == ["X1-TEST-E5"]
    assert not any("market" in c or "refuel" in c for c in server.calls)
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-E5", 0)


async def test_already_there_just_docks():
    server = world(status="IN_ORBIT")
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-A1"))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "POST " + SHIP + "/dock"]


async def test_waypoint_list_is_paged_twenty_at_a_time():
    server = world(fillers=30)  # 36 waypoints: 2 pages
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE
    assert len(final.coords) == 36
    assert server.calls.count("GET " + WAYPOINTS) == 2


async def test_fake_server_filters_waypoints_by_trait():
    server = world(fillers=30)
    markets = await make_api(server.transport()).systems.list_waypoints("X1-TEST", traits="MARKETPLACE", limit=20)
    assert sorted(w.symbol for w in markets) == ["X1-TEST-A1", "X1-TEST-B2", "X1-TEST-G6", "X1-TEST-N3"]


async def test_starting_in_transit_gathers_during_the_flight_then_continues():
    server = world(status="IN_ORBIT")
    server.handle(httpx.Request("POST", "https://fake.test/v2" + SHIP + "/navigate",
                                json={"waypointSymbol": "X1-TEST-B2"}))  # 67 fuel: 33 left on arrival
    server.calls.clear()
    arrival = server.ships["SHIP-1"].arrival
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert final.origin == "X1-TEST-B2"  # planned from where it was going
    assert [(h.waypoint, h.refuel) for h in final.hops] == [("X1-TEST-B2", True), ("X1-TEST-D4", False)]
    assert server.calls == GATHER + ["POST " + SHIP + "/dock", "POST " + SHIP + "/refuel", "POST " + SHIP + "/orbit",
                                     "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 15)
    assert server.clock.now() > arrival


async def test_resume_between_hops_rereads_the_ship_and_continues():
    server, store = world(), StateStore.in_memory()
    reference, _ = await run_actor(world(), StateStore.in_memory(), travel())
    # Saved between hops: the first hop is done (ship refuelled at B2) and the process restarted.
    server.ships["SHIP-1"].location = "X1-TEST-B2"
    state = travel(phase=TravelPhase.HOP)
    state.system, state.coords, state.speed, state.fuel_capacity = "X1-TEST", reference.coords, 30, 100
    state.marketplaces, state.fuel_stations, state.markets_read = reference.marketplaces, reference.fuel_stations, True
    state.origin, state.hops, state.cursor = "X1-TEST-A1", reference.hops, 1
    state.location, state.nav_status, state.fuel = "X1-TEST-B2", "DOCKED", 100
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE and final.replans == 0
    assert server.calls == ["GET " + SHIP, "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate",
                            "POST " + SHIP + "/dock"]


async def test_off_route_ship_is_replanned():
    server, store = world(), StateStore.in_memory()
    reference, _ = await run_actor(world(), StateStore.in_memory(), travel())
    # The state says "at A1, about to fly to B2", but the ship is really at N3 with 80 fuel left.
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].fuel = "X1-TEST-N3", 80
    state = travel(phase=TravelPhase.HOP)
    state.system, state.coords, state.speed, state.fuel_capacity = "X1-TEST", reference.coords, 30, 100
    state.marketplaces, state.fuel_stations, state.markets_read = reference.marketplaces, reference.fuel_stations, True
    state.origin, state.hops, state.location, state.nav_status, state.fuel = (
        "X1-TEST-A1", reference.hops, "X1-TEST-A1", "DOCKED", 100)
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE and final.replans == 1
    assert final.origin == "X1-TEST-N3" and [h.waypoint for h in final.hops] == ["X1-TEST-D4"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 10)  # just D4's escape reserve


# --- failed hops ---------------------------------------------------------------------------------------------------


def drain_fuel_on_navigate(server: FakeServer, fuel: int = 10, times: int = 1) -> FakeServer:
    """Something else burns the ship's fuel just before its next `times` navigate requests (e.g. a stale plan)."""
    left = [times]

    def hook(call: str) -> None:
        if call == "POST " + SHIP + "/navigate" and left[0] > 0:
            left[0] -= 1
            server.ships["SHIP-1"].fuel = fuel
    server.on_request = hook
    return server


async def test_hop_short_of_fuel_is_replanned_with_a_fuel_stop():
    server = drain_fuel_on_navigate(world())
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-B2"))
    assert final.status is Status.DONE, final.last_error
    assert final.hop_failures == 1 and final.replans == 1 and final.sub is None
    assert final.origin == "X1-TEST-A1" and [(h.waypoint, h.refuel) for h in final.hops] == [
        ("X1-TEST-A1", True), ("X1-TEST-B2", False)]
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, market("B2"),  # B2 sells fuel: no reserve needed
                            "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate",  # 4203: the hop fails at once
                            "GET " + SHIP, market("N3"), market("A1"), market("G6"),  # replan: ship, other markets
                            "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel", "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-B2", 100 - 67)


async def test_trip_gives_up_after_repeated_hop_failures():
    server = drain_fuel_on_navigate(world(), times=10)
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-B2"))
    assert final.status is Status.FAILED and final.hop_failures == MAX_HOP_FAILURES
    assert "ChildFailed" in final.last_error and "4203" in final.last_error
    assert server.calls.count("POST " + SHIP + "/navigate") == MAX_HOP_FAILURES + 1


async def test_hop_failing_permanently_for_another_reason_fails_the_trip():
    server = world(fuel=30)
    server.credits = 0  # the refuel at A1 is refused: 4600, permanent, and replanning cannot fix it
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.FAILED and final.hop_failures == 0
    assert final.sub.error_code == 4600 and final.sub.failed_permanently
    assert "POST " + SHIP + "/navigate" not in server.calls


async def test_replanned_trip_is_crash_safe():
    await assert_crash_safe(lambda: drain_fuel_on_navigate(world()), lambda: travel(dest="X1-TEST-B2"))


# --- leases ------------------------------------------------------------------------------------------------------


async def test_travel_holds_its_ship_for_the_whole_trip():
    server, store = world(), StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        trip = travel()
        supervisor.add(trip)
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-A1"))
        for _ in range(200):  # until the trip is inside a hop (a called NavigateTo, same ship, same lease)
            await asyncio.sleep(0)
            if supervisor.snapshot()[0].get("sub"):
                break
        assert supervisor.snapshot()[0]["sub"]["kind"] == "navigate"
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-A1"))
        assert (await supervisor.wait(trip.actor_id)).status is Status.DONE
        supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-B2"))  # released at the end


# --- crash replay ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("start", ["DOCKED", "IN_ORBIT"])
async def test_travel_is_crash_safe(start):
    report = await assert_crash_safe(lambda: world(status=start), travel)
    assert report.scenarios == 2 * report.reference_calls > 0


async def test_travel_with_refuel_at_start_is_crash_safe():
    report = await assert_crash_safe(lambda: world(fuel=30), travel)
    assert report.reference_calls >= 12


async def test_direct_travel_is_crash_safe():
    await assert_crash_safe(lambda: world(status="IN_ORBIT"), lambda: travel(dest="X1-TEST-N3"))


# --- cargo fuel ----------------------------------------------------------------------------------------------------


def line_world(cargo: dict[str, int] | None = None, fuel: int = 400) -> FakeServer:
    """
    A1 (fuel) -- 300 -- W1 -- 300 -- W2 -- 300 -- L4, tank 400, hold 40. Only A1 and T5 (a detour 120 off W2) sell
    fuel, and nothing else has a market. A1 -> T5 is 612: out of a tank's reach, so without cargo fuel there is no
    CRUISE route to L4.
    """
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-W1", 300, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-W2", 600, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-L4", 900, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-T5", 600, 120)
    server.add_ship("SHIP-1", "X1-TEST-A1", fuel=fuel, cargo=dict(cargo or {}))
    return server


def cargo_hops(final) -> list[tuple]:
    return [(h.waypoint.removeprefix("X1-TEST-"), h.refuel, h.buy_fuel, h.cargo_refuel) for h in final.hops]


async def test_cargo_fuel_trip_flies_straight_and_arrives_full():
    server = line_world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert cargo_hops(final) == [("A1", False, 9, 0), ("W1", False, 0, 2), ("W2", False, 0, 3), ("L4", False, 0, 4)]
    assert server.calls[2:] == [
        market("T5"), market("A1"),  # planning: every market, nearest L4 first
        market("A1"), "POST " + SHIP + "/purchase",  # FUEL's trade volume (180) covers the 9 units at once
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel",
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel",
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel"]
    snap = server.snapshot()
    assert snap["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-L4", 400) and snap["cargo"]["SHIP-1"] == []
    assert snap["credits"] == 100_000 - 9 * server.fuel_price
    assert final.cargo_fuel == 0 and final.cargo_room == 40


async def test_cargo_fuel_buys_in_trade_volume_steps():
    server = line_world()
    server.fuel_volume = 4
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count("POST " + SHIP + "/purchase") == 3  # 4 + 4 + 1
    assert server.snapshot()["cargo"]["SHIP-1"] == []


async def test_cargo_fuel_partial_fit_uses_a_station_for_the_rest():
    server = line_world(cargo={"IRON_ORE": 37})  # room for 3 FUEL
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4", keep_escape_fuel=False))
    assert final.status is Status.DONE, final.last_error
    assert cargo_hops(final) == [("A1", False, 3, 0), ("W1", False, 0, 3), ("T5", True, 0, 0), ("L4", False, 0, 0)]
    snap = server.snapshot()
    assert snap["cargo"]["SHIP-1"] == [("IRON_ORE", 37)] and snap["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-L4", 77)


async def test_partial_cargo_fuel_keeps_the_escape_reserve():
    # L4 is 323 from fuel (T5). The 3 units go into the tank on arrival instead (77 + 300), and since the tank alone
    # cannot reach T5 from W1, the first leg drifts (300 units: less drifting than W1 -> T5).
    server = line_world(cargo={"IRON_ORE": 37})
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert cargo_hops(final) == [("A1", False, 3, 0), ("W1", False, 0, 0), ("T5", True, 0, 0), ("L4", False, 0, 3)]
    assert [h.mode for h in final.hops] == ["CRUISE", "DRIFT", "CRUISE", "CRUISE"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-L4", 377)


async def test_full_hold_cannot_carry_fuel_and_drifts():
    server = line_world(cargo={"IRON_ORE": 40})
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert "DRIFT" in [h.mode for h in final.hops] and not any(h.buy_fuel for h in final.hops)
    assert "POST " + SHIP + "/purchase" not in server.calls


async def test_cargo_fuel_can_be_turned_off():
    server = line_world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4", use_cargo_fuel=False))
    assert final.status is Status.DONE, final.last_error
    assert "DRIFT" in [h.mode for h in final.hops] and "POST " + SHIP + "/purchase" not in server.calls


async def test_cargo_fuel_trip_is_crash_safe():
    report = await assert_crash_safe(line_world, lambda: travel(dest="X1-TEST-L4"))
    assert report.reference_calls >= 18


async def test_cargo_fuel_trip_with_small_purchases_is_crash_safe():
    def world_() -> FakeServer:
        server = line_world()
        server.fuel_volume = 4
        return server
    await assert_crash_safe(world_, lambda: travel(dest="X1-TEST-L4"))
