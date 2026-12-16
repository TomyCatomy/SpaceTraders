"""A site's `keep`: kept goods are held in the store, not sold; a diversion draws on them first; a full store sells."""
import pytest
from support.extraction import extraction, mine_site, seeded_cache, world
from support.extraction_diversion import OP, claim, contract_world

from actors.extraction import ExtractionControl, extraction_view
from actors.extraction.holding import kept_of, pick, to_store
from actors.extraction.setsite import SetSite
from actors.multi_ship import AllocationError
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore


def kept_state(**kwargs):
    return extraction(actor_id=OP, sites=[mine_site(keep=["IRON_ORE"])], **kwargs)


def cargo(server, ship: str) -> dict[str, int]:
    return dict(server.ships[ship].cargo)


async def test_kept_goods_go_to_the_store_and_the_rest_is_sold():
    server = world()
    server.ships["ST1"].cargo_capacity = 100
    final, _ = await run_actor(server, StateStore.in_memory(), kept_state(), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert "IRON_ORE" not in final.sold and final.sold.get("COPPER_ORE")
    assert cargo(server, "ST1").get("IRON_ORE", 0) > 0 and "COPPER_ORE" not in cargo(server, "ST1")


async def test_a_full_store_sells_the_kept_goods():
    server = world()
    server.ships["ST1"].cargo_capacity = 3
    final, _ = await run_actor(server, StateStore.in_memory(), kept_state(), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert cargo(server, "ST1").get("IRON_ORE", 0) <= 3 and final.sold.get("IRON_ORE", 0) > 0


async def test_a_diversion_draws_on_the_held_stock_first():
    server = contract_world()
    server.ships["ST1"].cargo["IRON_ORE"] = 8  # held before the run
    state = kept_state(diversions=[claim()])
    final, _ = await run_actor(server, StateStore.in_memory(), state, cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].terms[0].fulfilled == 8 and "IRON_ORE" not in final.sold


def test_what_a_giver_hands_over_and_what_goes_to_the_store():
    kept = {"IRON_ORE"}
    goods = {"IRON_ORE": 5, "COPPER_ORE": 2}
    assert pick(goods, {}, kept) == ("COPPER_ORE", 2) and pick({"IRON_ORE": 5}, {}, kept) is None
    assert pick(goods, {"IRON_ORE": 3}, kept) == ("IRON_ORE", 3)
    assert to_store(goods, kept) == ("IRON_ORE", 5) and to_store({"COPPER_ORE": 2}, kept) == ("COPPER_ORE", 2)
    assert kept_of(mine_site(keep=["X"])) == {"X"} and kept_of(mine_site(keep=["X"], store=None)) == {"X"}


def test_set_site_replaces_keep_and_prefer_goods():
    state = extraction(sites=[mine_site()])
    SetSite(state.sites[0].waypoint, keep=["iron_ore", "IRON_ORE"], prefer_goods=["COPPER_ORE"])(state)
    assert state.sites[0].keep == ["IRON_ORE"] and state.sites[0].prefer_goods == ["COPPER_ORE"]
    SetSite(state.sites[0].waypoint, keep=[])(state)
    assert state.sites[0].keep == [] and state.sites[0].prefer_goods == ["COPPER_ORE"]
    with pytest.raises(AllocationError):
        SetSite("NOWHERE", keep=[])(state)


def test_the_view_shows_the_keep_list_and_the_held_stock():
    state = kept_state(held={"X1-TEST-AST": {"IRON_ORE": 6}})
    [site] = extraction_view(state)["sites"]
    assert site["keep"] == ["IRON_ORE"] and site["held"] == {"IRON_ORE": 6} and site["prefer_goods"] == []
    assert site["goods"] == {"IRON_ORE": "keep"} and "keep" in site["available"]


async def test_keep_is_set_live_through_the_control():
    from asyncio import sleep

    from harness.crash import make_api
    from runtime.actor import StepContext
    from runtime.supervisor import Supervisor
    server, store = world(), StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seeded_cache(store))
    async with Supervisor(ctx, store) as supervisor:
        control = ExtractionControl(supervisor, lambda: {})
        supervisor.add(extraction(actor_id=OP, max_trips=None))
        await sleep(0)
        await control.set_site(OP, mine_site().waypoint, keep=["ICE_WATER"], prefer_goods=["COPPER_ORE"])
        site = supervisor.get(OP).sites[0]
        assert site.keep == ["ICE_WATER"] and site.prefer_goods == ["COPPER_ORE"]
        await supervisor.update(OP, lambda s: setattr(s, "stopping", True))
        supervisor.nudge(OP)
        await supervisor.wait(OP)


def pooled_iron(snapshot: dict) -> dict:
    """The kept good counted over every hold: a full store makes the extractor keep the rest, and how much each holds
    at the end depends on timing between the actors."""
    cargo = {ship: [(g, n) for g, n in goods if g != "IRON_ORE"] for ship, goods in snapshot["cargo"].items()}
    iron = sum(n for goods in snapshot["cargo"].values() for g, n in goods if g == "IRON_ORE")
    return snapshot | {"cargo": cargo, "iron": iron}


@pytest.mark.slow
async def test_an_extraction_with_a_kept_good_is_crash_safe():
    report = await assert_crash_safe(world, kept_state, cache=seeded_cache, extra_actors=1, compare=pooled_iron)
    assert report.scenarios == report.expected_scenarios
