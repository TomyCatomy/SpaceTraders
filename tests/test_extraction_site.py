"""Extraction sites: an extractor, a parked store, a surveyor and a transport selling at the best markets."""
import pytest
from support.extraction import AST, B1, GAS, extraction, gas_site, mine_site, seeded_cache, world

from actors.cyclical import CyclicalState
from actors.extraction import ExtractionState, SiteRole, SiteSpec, SiteStandState, stop_extraction
from actors.extraction.loans import take_offered
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore


def transfers(server: FakeServer) -> list[str]:
    return [c.split("/")[3] for c in server.calls if c.endswith("/transfer")]


async def test_a_mining_site_buffers_in_the_store_and_the_transport_sells_at_the_best_market():
    server = world()
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, extraction(), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.trip_count == 1 and final.trips[0]["site"] == AST
    assert final.sold == {"IRON_ORE": 12, "COPPER_ORE": 4} and final.earned == 12 * 70 + 4 * 120  # B1: best for both
    assert server.ships["T1"].location == B1 and server.ships["ST1"].location == AST
    assert set(transfers(server)) == {"M1", "ST1"}  # extractor -> store, store -> transport: by the site actor
    assert "POST /my/ships/M1/jettison" in server.calls  # ICE_WATER: no market buys it
    assert not any("4271" in c for c in server.calls) and store.leases() == {}
    legs = [store.get(c) for c in store.children_of(final.actor_id)]
    assert all(isinstance(leg, CyclicalState) for leg in legs)
    assert {leg.ship for leg in legs} == {"M1", "ST1", "T1"}
    assert final.max_yield == {"M1": 4}


async def test_a_siphon_site_sells_each_gas_where_it_pays():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), extraction([gas_site()]), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert any(c.endswith("/siphon") for c in server.calls) and not any("/extract" in c for c in server.calls)
    trip = final.trips[0]
    assert trip["site"] == GAS and sum(trip["sold"].values()) == 16 and final.earned > 0


async def test_one_transport_serves_both_sites():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), extraction([mine_site(), gas_site()], max_trips=4),
                               cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert {trip["site"] for trip in final.trips} == {AST, GAS} and {t["ship"] for t in final.trips} == {"T1"}


async def test_the_surveyor_keeps_surveys_in_stock_and_the_miner_uses_them():
    server = world()
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, extraction([mine_site(surveyor="SV", surveys=2)]), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert any(c.endswith("/survey") for c in server.calls) and any("/extract/survey" in c for c in server.calls)
    assert server.ships["SV"].location == AST


async def test_without_a_store_the_transport_waits_for_the_extractor():
    server = world(transport_hold=8)
    final, _ = await run_actor(server, StateStore.in_memory(), extraction([mine_site(store=None)]),
                               cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert set(transfers(server)) == {"M1"} and final.trip_count == 1


async def test_stopping_releases_every_ship():
    state = extraction(max_trips=None)
    stop_extraction(state)
    assert state.stopping
    final, _ = await run_actor(world(), StateStore.in_memory(), state, cache=seeded_cache)
    assert final.status is Status.DONE and final.trip_count == 0


def test_validation_and_borrowing():
    with pytest.raises(ValueError, match="two roles"):
        ExtractionState(sites=[mine_site()], transports=["M1"])
    state = ExtractionState(sites=[SiteSpec(waypoint=AST, extractors=["M1"])], transports_wanted=2, phase="RUN",
                            system="X1-TEST")
    assert state.ship_request().count == 3 and state.offer_ships(["M1", "P1", "P2"]) == ["P1", "P2"]

    class Ctx:
        supervisor = None
    assert take_offered(state, Ctx()) and state.sites[0].store == "P1" and state.transports == ["P2"]
    assert state.borrowed == ["P1", "P2"] and state.ship_request().count == 1
    assert {"ship:P1", "ship:P2"} <= state.claims()


def test_stand_by_roles():
    give = SiteStandState(ship="M1", role=SiteRole.GIVE, cargo={"FUEL": 2})
    take = SiteStandState(ship="T1", role=SiteRole.TAKE, cargo_capacity=4, cargo={"IRON_ORE": 4})
    store = SiteStandState(ship="ST1", role=SiteRole.STORE, cargo_capacity=4, cargo={"IRON_ORE": 4})
    assert give.over() and take.over() and take.is_fulfilled() and not store.over()
    assert SiteStandState(ship="ST1", released=True).over()


class SiteWorld(FakeServer):
    """Crash replay: the FakeClock interleaves the extractor and the transport step by step, so a crash can move
    which yield lands in the store before the transport takes its load; what is left aboard the extractor and the
    store may differ, everything else must match."""

    def snapshot(self) -> dict:
        snapshot = super().snapshot()
        snapshot["cargo"] = {ship: cargo for ship, cargo in snapshot["cargo"].items() if ship not in ("M1", "ST1")}
        return snapshot


def site_world() -> SiteWorld:
    server = world()
    server.ships["ST1"].location, server.ships["ST1"].status = AST, "IN_ORBIT"
    server.ships["ST1"].cargo = {"IRON_ORE": 16}  # the transport's load is in store already: one transfer
    replay = SiteWorld(clock=server.clock)
    replay.__dict__.update({k: v for k, v in server.__dict__.items() if k != "clock"})
    return replay


async def test_a_site_is_crash_safe():
    report = await assert_crash_safe(site_world, extraction, cache=seeded_cache)
    assert report.scenarios == 2 * report.reference_calls
