"""ExtractionControl: ships join and leave a running extraction by role, and extractors move to another site."""
import asyncio

import pytest
from support.extraction import A1, AST, GAS, extraction, gas_site, mine_site, seed, world

from actors.extraction import ExtractionControl, ExtractionState
from actors.extraction.changes import AddRole, NotAnExtraction, Remove
from actors.extraction.leaving import settle_leaving
from actors.extraction.moves import MoveExtractors
from actors.jobs import ShipInfo
from actors.multi_ship import AllocationError, ShipAlreadyHeld, ShipLeased, ShipNotHeld, UnknownShip
from harness.crash import assert_crash_safe, make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

AST2 = "X1-TEST-AST2"


def fleet(server) -> dict[str, ShipInfo]:
    return {s: ShipInfo(symbol=s, system="X1-TEST", waypoint=ship.location, nav_status="IN_ORBIT", role=ship.role,
                        frame=ship.frame, cargo_capacity=ship.cargo_capacity) for s, ship in server.ships.items()}


def no_lease(*_):
    return None


def test_changes_on_the_state():
    s = extraction([mine_site(surveyor="SV")], system="X1-TEST")
    AddRole(no_lease, "transport", ["T2"])(s)
    AddRole(no_lease, "extractor", ["M2"], AST2, "MINE")(s)
    assert s.transports == ["T1", "T2"] and s.site_of(AST2).extractors == ["M2"] and not s.site_of(AST2).want_store
    AddRole(no_lease, "store", ["ST9"], AST)(s)  # replaces ST1, which retires
    assert s.sites[0].store == "ST9" and s.sites[0].retiring == ["ST1"] and s.leaving == {"ST1": None}
    assert s.unread == ["T2", "M2", "ST9"] and "ship:ST1" in s.claims()
    for bad in [AddRole(no_lease, "store", ["X", "Y"], AST), AddRole(no_lease, "pilot", ["X"]),
                AddRole(no_lease, "surveyor", ["X"], GAS), AddRole(no_lease, "store", ["X"], "NOWHERE"),
                AddRole(no_lease, "extractor", ["X"], AST, "SIPHON")]:
        with pytest.raises(AllocationError):
            bad(s)
    with pytest.raises(ShipAlreadyHeld):
        AddRole(no_lease, "transport", ["M1"])(s)
    Remove(["SV", "T2"])(s)
    assert s.sites[0].surveyor is None and s.leaving == {"ST1": None, "SV": None, "T2": None}
    with pytest.raises(ShipNotHeld):
        Remove(["NOPE"])(s)
    MoveExtractors(["M1"], AST2)(s)
    assert s.leaving["M1"] == AST2
    assert settle_leaving(s) == ["ST1", "SV", "T2"] and s.leaving == {}
    assert s.sites[0].extractors == [] and s.site_of(AST2).extractors == ["M2", "M1"] and s.transports == ["T1"]
    assert s.released == ["ST1", "SV", "T2"] and "ship:ST1" not in s.claims()


def test_a_change_leaves_the_wait_of_an_extraction_that_has_a_step_to_finish():
    s = extraction([mine_site()], system="X1-TEST")
    s.sub, s.awaiting_nudge = ExtractionState(sites=[mine_site()]), True  # busy in a sub-actor: not to be woken
    Remove(["T1"])(s)
    assert s.awaiting_nudge and s.busy_until is None and "T1" in s.leaving


def test_a_running_extraction_may_have_sites_without_extractors_and_a_store_not_wanted():
    s = ExtractionState(sites=[mine_site(extractors=[], store=None, want_store=False)], phase="RUN", system="X")
    assert s.ship_request() is None


async def wait_until(check, limit: int = 200_000) -> None:
    for _ in range(limit):
        if check():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


async def test_ships_join_and_leave_a_running_extraction():
    server = world()
    server.add_asteroid(AST2, 30, 20, ["COPPER_ORE"])
    server.add_ship("T2", A1, cargo_capacity=16, speed=10, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server))
    async with Supervisor(ctx, store) as supervisor:
        control = ExtractionControl(supervisor, lambda: fleet(server))
        state = extraction([mine_site(), gas_site(store=None, want_store=False)], max_trips=6)
        supervisor.add(state)
        with pytest.raises(UnknownShip):
            await control.add_ships(state.actor_id, "transport", ["NOPE"])
        with pytest.raises(ShipLeased):
            supervisor.leases.lease("other", None, {ship_lease("SV")})
            await control.add_ships(state.actor_id, "surveyor", ["SV"], AST)
        supervisor.leases.release("other")
        assert await control.add_ships(state.actor_id, "transport", ["T2"]) == ["T2"]
        await control.add_ships(state.actor_id, "surveyor", ["SV"], AST)
        await wait_until(lambda: supervisor.get(state.actor_id).trip_count >= 1)
        await control.move_extractors(state.actor_id, ["M1"], AST2)
        await control.remove_ships(state.actor_id, ["T1", "SV"])
        await wait_until(lambda: "T1" in supervisor.get(state.actor_id).released)
        final = await supervisor.wait(state.actor_id)
        assert final.status is Status.DONE, final.last_error
        assert {"T1", "SV", "ST1"} <= set(final.released) and final.transports == ["T2"]
        assert final.site_of(AST) is None and final.site_of(AST2).extractors == ["M1"]  # AST: no extractor left
        assert "T2" in {t["ship"] for t in final.trips} and server.ships["M1"].location == AST2
    with pytest.raises(NotAnExtraction):
        ExtractionControl(supervisor, lambda: {}).state(state.actor_id)


def moving() -> ExtractionState:
    """M1 is to move from AST to AST2, a new site without a store: it goes there before its first cycle."""
    ast2 = mine_site(waypoint=AST2, extractors=[], store=None, want_store=False)
    state = extraction([mine_site(store=None), ast2], transports=("T1",))
    state.leaving = {"M1": AST2}
    return state


class MovingWorld(FakeServer):
    """Crash replay: the FakeClock interleaves the extractor and the transport step by step, so a crash can change
    how many yields the extractor makes before the transport's load is complete; what is left aboard it may
    differ (as in test_extraction_site's SiteWorld)."""

    def snapshot(self) -> dict:
        snapshot = super().snapshot()
        snapshot["cargo"] = {ship: cargo for ship, cargo in snapshot["cargo"].items() if ship != "M1"}
        return snapshot


def moving_world() -> MovingWorld:
    server = world(transport_hold=8)
    server.add_asteroid(AST2, 30, 20, ["COPPER_ORE"])
    replay = MovingWorld(clock=server.clock)
    replay.__dict__.update({k: v for k, v in server.__dict__.items() if k != "clock"})
    return replay


def moving_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), moving_world())


async def test_moving_an_extractor_is_crash_safe():
    report = await assert_crash_safe(moving_world, moving, cache=moving_cache)
    assert report.scenarios == report.expected_scenarios
