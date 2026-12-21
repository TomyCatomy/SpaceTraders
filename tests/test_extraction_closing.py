"""Winding a site down: the last extractor leaves, then store and surveyor are released and the site is gone."""
import asyncio

import pytest
from support.extraction import A1, AST, GAS, extraction, gas_site, mine_site, seed, world

from actors.extraction import ExtractionControl, close_empty_sites, stranded
from actors.extraction.moves import MoveExtractors, RemoveSite
from actors.jobs import ShipInfo
from actors.multi_ship import AllocationError
from harness.crash import assert_crash_safe, make_api
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def fleet(server) -> dict[str, ShipInfo]:
    return {s: ShipInfo(symbol=s, system="X1-TEST", waypoint=ship.location, nav_status="IN_ORBIT", role=ship.role,
                        frame=ship.frame, cargo_capacity=ship.cargo_capacity) for s, ship in server.ships.items()}


def two_sites(**kwargs):
    return extraction([mine_site(surveyor="SV"), gas_site()], max_trips=50, **kwargs)


def test_an_empty_site_retires_its_store_and_surveyor_and_goes_when_they_have_left():
    s = two_sites()
    s.leaving = {"M1": None}
    assert stranded(s, ["D1"]) == ["ST1", "SV", "ST2"]  # M1 is leaving, too
    s.leaving = {}
    assert stranded(s, ["M1"]) == ["ST1", "SV"] and stranded(s, ["D1"]) == ["ST2"] and stranded(s, ["T1"]) == []
    s.sites[0].extractors = []
    assert close_empty_sites(s) == [] and [x.waypoint for x in s.sites] == [AST, GAS]
    assert s.leaving == {"ST1": None, "SV": None} and s.sites[0].retiring == ["ST1", "SV"] and not s.stopping
    assert s.sites[0].store is None and not s.sites[0].want_store and s.ship_request() is None
    s.sites[0].retiring = []  # they have left
    assert close_empty_sites(s) == [AST] and [x.waypoint for x in s.sites] == [GAS] and not s.stopping


def test_a_site_ships_are_moving_to_is_not_closed_and_a_transport_on_the_way_keeps_it():
    s = two_sites()
    s.sites[1].extractors, s.leaving = [], {"M1": GAS}
    assert close_empty_sites(s) == [] and s.sites[1].store == "ST2"
    s.leaving = {}
    s.sites[1].store, s.heading = None, {"T1": GAS}
    assert close_empty_sites(s) == [] and len(s.sites) == 2
    s.heading = {}
    assert close_empty_sites(s) == [GAS]


def test_the_last_site_gone_stops_the_extraction():
    s = extraction([gas_site(store=None, want_store=False, extractors=[])])
    assert close_empty_sites(s) == [GAS] and s.sites == [] and s.stopping


def test_removing_a_site_removes_its_extractors_and_refuses_the_odd():
    s = two_sites()
    change = RemoveSite(AST)
    change(s)
    assert s.leaving == {"M1": None} and change.finishing == []
    with pytest.raises(AllocationError):
        RemoveSite(AST)(s)  # already on its way out
    with pytest.raises(AllocationError):
        RemoveSite("NOWHERE")(s)
    s.leaving = {}
    MoveExtractors(["M1"], GAS)(s)
    with pytest.raises(AllocationError):
        RemoveSite(GAS)(s)  # an extractor is moving there


async def wait_until(check, limit: int = 300_000) -> None:
    for _ in range(limit):
        if check():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


async def test_removing_the_last_extractors_winds_the_sites_down_and_ends_the_extraction():
    server = world()
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server))
    async with Supervisor(ctx, store) as supervisor:
        control = ExtractionControl(supervisor, lambda: fleet(server))
        state = two_sites()
        supervisor.add(state)
        await wait_until(lambda: supervisor.get(state.actor_id).trip_count >= 1 or server.calls.count(
            "POST /my/ships/D1/siphon") > 0)
        assert control.stranded(state.actor_id, ["D1"]) == ["ST2"]
        await control.remove_ships(state.actor_id, ["D1"])  # the last extractor of the gas site
        await wait_until(lambda: GAS not in [x.waypoint for x in supervisor.get(state.actor_id).sites])
        now = supervisor.get(state.actor_id)
        assert {"D1", "ST2"} <= set(now.released) and [x.waypoint for x in now.sites] == [AST]
        assert "ship:ST2" not in now.claims() and now.status is Status.RUNNING
        assert await control.remove_site(state.actor_id, AST) == ["M1", "ST1", "SV"]
        final = await supervisor.wait(state.actor_id)
        assert final.status is Status.DONE, final.last_error
        assert final.sites == [] and {"M1", "ST1", "SV"} <= set(final.released)
        assert final.claims() == {"ship:T1"} or final.claims() == set()


def emptied() -> object:
    """Both sites lose their last extractor at once (no transport is ever needed)."""
    s = extraction([mine_site(surveyor="SV"), gas_site()], transports=())
    s.leaving = {"M1": None, "D1": None}
    return s


def last_one() -> object:
    s = extraction([mine_site(surveyor="SV")])
    s.leaving = {"M1": None}
    return s


def seeded(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), world())


async def test_winding_a_site_down_is_crash_safe():
    await assert_crash_safe(world, emptied, cache=seeded)
    await assert_crash_safe(world, last_one, cache=seeded)
    assert A1  # the world's market
