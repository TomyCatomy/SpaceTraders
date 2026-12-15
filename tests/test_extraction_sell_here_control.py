"""Sell-here sites: the `extraction` job's `sale`, and extractors added to, removed from and moved to one."""
import asyncio

import pytest
from support.extraction import AST, GAS, SIPHON, SYSTEM, T0, seed
from support.sell_here import GAS2, GM, sell_here_world, selling_here

from actors.extraction import ExtractionControl, NoSaleMarket, SiteSpec, stop_extraction
from actors.extraction.changes import AddRole
from actors.extraction.moves import MoveExtractors
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.multi_ship import AllocationError
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

GASES = {"HYDROCARBON", "LIQUID_HYDROGEN"}


def info(symbol: str, waypoint: str = GAS) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="EXCAVATOR", frame="FRAME_DRONE", system=SYSTEM, waypoint=waypoint,
                    nav_status="IN_ORBIT", cargo_capacity=8, mounts=[SIPHON])


def job(site: dict):
    cache = seed(SqlFetchCache(StateStore.in_memory().engine), sell_here_world())
    return JOBS.get("extraction").build(info("D1"), {"sites": [site]}, JobContext(now=T0, cache=cache))


def test_the_job_checks_for_a_market_nearby():
    state = job({"extractor": "D1", "mode": "SIPHON", "waypoint": GAS, "sale": "here"})
    site = state.sites[0]
    assert site.sale == "here" and site.sell_at == [GM] and site.store is None and not site.want_store
    assert state.missing() == 0  # nothing to borrow: no store, no transport
    with pytest.raises(NoSaleMarket, match="no known market"):
        job({"extractor": "D1", "mode": "SIPHON", "waypoint": GAS2, "sale": "here"})
    with pytest.raises(ValueError, match="no store"):
        job({"extractor": "D1", "mode": "SIPHON", "waypoint": GAS, "sale": "here", "store": "ST2"})
    assert not job({"extractor": "D1", "mode": "SIPHON", "waypoint": GAS}).sites[0].self_selling()  # as before


def test_changes_at_a_sell_here_site():
    s = selling_here()
    AddRole(lambda *_: None, "extractor", ["D2"], GAS)(s)  # sale None: as the site is
    assert s.sites[0].extractors == ["D1", "D2"]
    for bad in [AddRole(lambda *_: None, "store", ["ST2"], GAS),
                AddRole(lambda *_: None, "extractor", ["X"], GAS, sale="transport"),
                AddRole(lambda *_: None, "extractor", ["X"], GAS2, "SIPHON", sale="here")]:  # unchecked: no sell_at
        with pytest.raises(AllocationError):
            bad(s)
    MoveExtractors(["D2"], GAS2, "SIPHON", sale="here", sell_at=[GM])(s)
    assert s.site_of(GAS2) == SiteSpec(waypoint=GAS2, mode="SIPHON", sale="here", sell_at=[GM])


async def wait_until(check, limit: int = 200_000) -> None:
    for _ in range(limit):
        if check():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


def sellers(state) -> set[str]:
    return {t["ship"] for t in state.trips if t["site"] == GAS}


async def test_drones_join_leave_and_move_to_a_sell_here_site():
    server = sell_here_world()
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server))
    fleet = {s: info(s, ship.location) for s, ship in server.ships.items()}
    async with Supervisor(ctx, store) as supervisor:
        control = ExtractionControl(supervisor, lambda: fleet)
        normal = SiteSpec(waypoint=GAS2, mode="SIPHON", extractors=["D2"], want_store=False)
        state = selling_here([normal], transports=("T1",), max_trips=None)
        supervisor.add(state)
        with pytest.raises(AllocationError, match="sells transport"):
            await control.add_ships(state.actor_id, "extractor", ["D1"], GAS2, "SIPHON", sale="here")
        with pytest.raises(NoSaleMarket, match="survey it first"):  # a new site: checked against the cache
            await control.add_ships(state.actor_id, "extractor", ["M1"], AST, "MINE", sale="here")
        await control.move_extractors(state.actor_id, ["D2"], GAS, "SIPHON", sale="here")
        await control.add_ships(state.actor_id, "extractor", ["D1"], GAS)
        await wait_until(lambda: sellers(supervisor.get(state.actor_id)) == {"D1", "D2"})
        assert supervisor.get(state.actor_id).site_of(GAS).sell_at == [GM]
        assert await control.remove_ships(state.actor_id, ["D1"]) == ["D1"]  # it finishes its cycle, sale included
        await wait_until(lambda: "D1" in supervisor.get(state.actor_id).released)
        assert not GASES & set(server.ships["D1"].cargo)
        await supervisor.update(state.actor_id, stop_extraction)
        supervisor.nudge(state.actor_id)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert final.site_of(GAS).extractors == ["D2"] and final.site_of(GAS2) is None  # left empty: wound down
    assert {c.split("/")[3] for c in server.calls if c.endswith("/transfer")} <= {"D2"}  # at GAS2, before its move
    assert store.leases() == {}
