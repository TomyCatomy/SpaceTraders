"""Per-good modes of a site: its `goods` over the default `sale`, the modes available, and what each mode does."""
import pytest
from support.extraction import AST, GAS, extraction, mine_site, seed
from support.sell_here import GM, here_site, sell_here_world, selling_here

from actors.extraction import SiteSpec, extraction_view
from actors.extraction.modes import ModeUnavailable, available_modes, check_available
from actors.extraction.setsite import SetSite
from actors.multi_ship import AllocationError
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def mixed_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), sell_here_world())


def gas_goods(**goods) -> SiteSpec:
    """GAS with a store ST2 (transport sale), the market GM next to it, and D1's goods with their own modes."""
    return SiteSpec(waypoint=GAS, mode="SIPHON", extractors=["D1"], store="ST2", sell_at=[GM], goods=goods)


def test_a_site_maps_the_legacy_keep_list_onto_goods_and_checks_them():
    site = mine_site(keep=["iron_ore"], goods={"ICE_WATER": "Jettison"}, backup={"IRON_ORE": "here"}, sell_at=["M"])
    assert site.goods == {"IRON_ORE": "keep", "ICE_WATER": "jettison"} and site.backup == {"IRON_ORE": "here"}
    assert site.keep == ["IRON_ORE"] and site.jettison == ["ICE_WATER"]
    assert "keep" not in site.model_dump() and SiteSpec.model_validate(site.model_dump()) == site
    assert SiteSpec.model_validate(mine_site().model_dump() | {"keep": ["X"]}).goods == {"X": "keep"}
    for bad in ({"goods": {"FUEL": "jettison"}}, {"goods": {"X": "burn"}}, {"backup": {"X": "jettison"}},
                {"goods": {"X": "keep"}, "backup": {"X": "auto"}}, {"goods": {"X": "here"}}):
        with pytest.raises(ValueError):
            mine_site(**bad)


def test_set_site_merges_goods_replaces_the_lists_and_clears():
    state = extraction(sites=[mine_site(sell_at=["M"])])
    wp = AST
    SetSite(wp, goods={"iron_ore": "here", "COPPER_ORE": "keep"}, backup={"COPPER_ORE": "jettison"})(state)
    assert state.sites[0].goods == {"IRON_ORE": "here", "COPPER_ORE": "keep"}
    assert state.sites[0].backup == {"COPPER_ORE": "jettison"}
    SetSite(wp, keep=["ICE_WATER"], jettison=["IRON_ORE"])(state)  # lists replace the goods with that mode
    assert state.sites[0].goods == {"IRON_ORE": "jettison", "ICE_WATER": "keep"} and state.sites[0].backup == {}
    SetSite(wp, goods={"ICE_WATER": None, "IRON_ORE": "default"})(state)
    assert state.sites[0].goods == {}
    with pytest.raises(AllocationError, match="both keep and jettison"):
        SetSite(wp, keep=["A"], jettison=["a"])(state)
    with pytest.raises(AllocationError, match="only for a kept good"):
        SetSite(wp, backup={"A": "best"})(state)
    with pytest.raises(AllocationError, match="FUEL"):
        SetSite(wp, jettison=["FUEL"])(state)
    assert state.sites[0].goods == {}  # refused changes leave the site as it was


def test_the_available_modes_follow_the_ships_and_markets_and_a_refusal_lists_them():
    bare = extraction(sites=[mine_site(store=None, want_store=False)], transports=())
    site = bare.sites[0]
    assert available_modes(bare, site) == ["best", "keep", "jettison"]
    stocked = extraction(sites=[mine_site(sell_at=["M"])])
    assert available_modes(stocked, stocked.sites[0]) == ["transport", "here", "auto", "best", "keep", "jettison"]
    with pytest.raises(ModeUnavailable) as refused:
        check_available("OP", site, {"ICE_WATER": "transport"}, {}, available_modes(bare, site))
    error = refused.value
    assert error.code == "mode_unavailable" and "transport is not available" in str(error)
    assert [f.body for f in error.fix] == [{"goods": {"ICE_WATER": m}} for m in ("best", "keep", "jettison")]
    assert error.fix[0].path == f"/operations/OP/sites/{AST}" and error.fix[0].method == "PATCH"
    with pytest.raises(ModeUnavailable, match="backup modes"):
        check_available("OP", site, {}, {"X": "keep"}, available_modes(bare, site))
    check_available("OP", site, {"A": "keep", "B": "jettison"}, {"A": "best"}, available_modes(bare, site))


def test_the_view_shows_the_goods_modes_and_the_available_ones():
    state = extraction(sites=[mine_site(goods={"ICE_WATER": "jettison"})])
    state.sale_view[AST] = {"using": "transport", "effective": {"IRON_ORE": "transport", "ICE_WATER": "jettison"}}
    [site] = extraction_view(state)["sites"]
    assert site["goods"] == {"ICE_WATER": "jettison"} and site["jettison"] == ["ICE_WATER"] and site["keep"] == []
    assert site["effective"]["ICE_WATER"] == "jettison" and "transport" in site["available"]


async def test_a_good_sold_here_and_another_jettisoned_at_a_site_with_a_store():
    server = sell_here_world()
    state = selling_here([gas_goods(HYDROCARBON="here", LIQUID_HYDROGEN="jettison")], transports=("T1",), max_trips=2)
    final, _ = await run_actor(server, StateStore.in_memory(), state, cache=mixed_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.sold.get("HYDROCARBON") and "LIQUID_HYDROGEN" not in final.sold
    assert any(c == "POST /my/ships/D1/jettison" for c in server.calls)
    assert not any(c.endswith("/transfer") for c in server.calls)  # no good is left for the transports
    assert {t["ship"] for t in final.trips} == {"D1"}
    [site] = extraction_view(final)["sites"]
    assert site["effective"]["HYDROCARBON"] == "here" and site["effective"]["LIQUID_HYDROGEN"] == "jettison"
    assert "here" in site["available"] and site["goods"]["HYDROCARBON"] == "here"


async def test_a_good_taken_by_transports_at_a_site_that_sells_here_by_default():
    server = sell_here_world()
    site = here_site(goods={"LIQUID_HYDROGEN": "transport"})
    final, _ = await run_actor(server, StateStore.in_memory(), selling_here([site], transports=("T1",), max_trips=3),
                               cache=mixed_cache)
    assert final.status is Status.DONE, final.last_error
    assert {t["ship"] for t in final.trips} >= {"D1"} and final.transfers > 0
    handed = [c for c in server.calls if c.endswith("/transfer")]
    assert handed and all("/D1/" in c for c in handed)
    assert final.sold.get("HYDROCARBON") and final.sizing["sites"][GAS]["needed"] > 0  # the site hauls too


@pytest.mark.slow
async def test_a_site_with_goods_of_every_mode_is_crash_safe():
    def state():
        return selling_here([gas_goods(HYDROCARBON="here", LIQUID_HYDROGEN="jettison")], transports=("T1",),
                            max_trips=1)
    report = await assert_crash_safe(sell_here_world, state, cache=mixed_cache, extra_actors=1)
    assert report.scenarios == report.expected_scenarios
