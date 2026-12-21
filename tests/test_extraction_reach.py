"""Far sites on a running extraction: moved or added extractors (and a surveyor) get the site's far-site handling."""
import asyncio

import pytest
from support.far_site import A1, FAR, LASER, LOST, SYSTEM, far_seeded, far_world

from actors.extraction import ExtractionControl, ExtractionState, SiteAccess, SiteSpec
from actors.extraction.changes import AddRole
from actors.extraction.moves import MoveExtractors
from actors.jobs import ShipInfo
from actors.multi_ship import AllocationError
from harness.crash import assert_crash_safe, make_api
from runtime.actor import StepContext
from runtime.store import StateStore
from runtime.supervisor import Supervisor

NEAR = "X1-TEST-NEAR"


def near_world():
    """The far world, plus a near asteroid with the miner M1 and a second miner M2 and a second drone at A1."""
    server = far_world()
    server.add_asteroid(NEAR, 30, 0, ["IRON_ORE"])
    server.add_ship("M2", A1, mounts=[LASER], cargo_capacity=15, role="EXCAVATOR", fuel=80, fuel_capacity=80, speed=9,
                    frame="FRAME_DRONE")
    return server


def near_state(**kwargs) -> ExtractionState:
    site = SiteSpec(waypoint=NEAR, extractors=["M1"], store="ST1")
    return ExtractionState(sites=[site], transports=["T1"], max_trips=1, time_value=0.1, burn=False, system=SYSTEM,
                           **kwargs)


def fleet(server) -> dict[str, ShipInfo]:
    return {s: ShipInfo(symbol=s, system=SYSTEM, waypoint=ship.location, nav_status="DOCKED", role=ship.role,
                        frame=ship.frame, cargo_capacity=ship.cargo_capacity, fuel=ship.fuel,
                        fuel_capacity=ship.fuel_capacity) for s, ship in server.ships.items()}




async def wait_until(check, limit: int = 300_000) -> None:
    for _ in range(limit):
        if check():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


def running(server):
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=far_seeded(store))
    return Supervisor(ctx, store)


def test_the_changes_set_drift_on_new_and_existing_sites():
    s = near_state()
    AddRole(lambda *_: None, "extractor", ["M2"], FAR, "MINE", drift=True)(s)
    assert s.site_of(FAR).drift and not s.site_of(NEAR).drift
    AddRole(lambda *_: None, "surveyor", ["SV"], NEAR, drift=True)(s)
    assert s.site_of(NEAR).drift
    s = near_state()
    MoveExtractors(["M1"], FAR, drift=True)(s)
    assert s.site_of(FAR).drift and s.leaving == {"M1": FAR}


async def test_a_far_site_works_when_it_is_reachable_at_all_and_is_refused_when_not():
    server = near_world()
    async with running(server) as supervisor:
        control = ExtractionControl(supervisor, lambda: fleet(server))
        state = near_state()
        supervisor.add(state)
        with pytest.raises(AllocationError, match="drift is off"):
            await control.add_ships(state.actor_id, "extractor", ["M2"], LOST, "MINE", drift=False)  # 300 from A1
        with pytest.raises(AllocationError, match="drift is off"):
            await control.add_ships(state.actor_id, "extractor", ["SV"], FAR, "MINE", drift=False)
        assert supervisor.get(state.actor_id).site_of(FAR) is None and "M2" not in supervisor.get(
            state.actor_id).all_ships()
        await control.add_ships(state.actor_id, "extractor", ["M2"], FAR, "MINE")  # a miner: FUEL in the hold
        assert not supervisor.get(state.actor_id).site_of(FAR).drift
        await control.add_ships(state.actor_id, "surveyor", ["SV"], FAR)  # no hold: it must drift
        assert supervisor.get(state.actor_id).site_of(FAR).drift
        await wait_until(lambda: server.snapshot()["ships"]["M2"][1] == FAR and server.snapshot()["ships"]["SV"][1]
                         == FAR)
        assert server.snapshot()["flight_modes"]["SV"] == "DRIFT"
        await supervisor.cancel(state.actor_id)


async def test_a_site_no_ship_gets_to_is_refused(monkeypatch):
    server = near_world()
    async with running(server) as supervisor:
        control = ExtractionControl(supervisor, lambda: fleet(server))
        state = near_state()
        supervisor.add(state)
        monkeypatch.setattr("actors.extraction.reach.site_access", lambda *a: SiteAccess(ship="M2", how=None,
                                                                                         reachable=False))
        with pytest.raises(AllocationError, match="cannot reach"):
            await control.move_extractors(state.actor_id, ["M1"], LOST, "MINE")
        assert supervisor.get(state.actor_id).site_of(LOST) is None and supervisor.get(state.actor_id).leaving == {}
        await supervisor.cancel(state.actor_id)


async def test_moving_extractors_to_a_far_site_and_the_site_they_left_goes():
    server = near_world()
    async with running(server) as supervisor:
        control = ExtractionControl(supervisor, lambda: fleet(server))
        state = near_state()
        supervisor.add(state)
        await control.move_extractors(state.actor_id, ["M1"], FAR, "MINE", drift=True)
        await wait_until(lambda: supervisor.get(state.actor_id).site_of(NEAR) is None)
        now = supervisor.get(state.actor_id)
        assert now.site_of(FAR).extractors == ["M1"] and now.site_of(FAR).drift and "ST1" in now.released
        await wait_until(lambda: server.snapshot()["ships"]["M1"][1] == FAR)
        await supervisor.cancel(state.actor_id)


def moving() -> ExtractionState:
    """M1 is to move from NEAR to the far site before its first cycle; the far site is made with its drift."""
    s = near_state()
    s.sites = [s.sites[0], SiteSpec(waypoint=FAR, extractors=[], store=None, want_store=False, drift=True)]
    s.leaving = {"M1": FAR}
    return s


async def test_moving_to_a_far_site_is_crash_safe():
    await assert_crash_safe(near_world, moving, cache=far_seeded)
