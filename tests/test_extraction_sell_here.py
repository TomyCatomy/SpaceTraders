"""Sell-here sites: extractors sell their own cargo at a market on (or next to) the site, no store or transport."""
from datetime import datetime

import pytest
from support.extraction import AST, GAS, mine_site, seed
from support.sell_here import GAS2, GM, here_site, sell_here_world, selling_here

from actors.extraction import NoSaleMarket, SiteSpec, extraction_view, rank_sites, resolve_sell_at
from actors.extraction.sizing import site_need
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def sell_here_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), sell_here_world())


def sales(server, ship: str) -> list[str]:
    return [c for c in server.calls if c == f"POST /my/ships/{ship}/sell"]


async def test_extractors_sell_their_own_cargo_at_the_market_on_the_spot():
    server, store = sell_here_world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, selling_here(max_trips=2), cache=sell_here_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.trip_count == 2 and {t["ship"] for t in final.trips} == {"D1"}
    assert {t["site"] for t in final.trips} == {GAS} and not any(c.endswith("/transfer") for c in server.calls)
    assert final.sold and final.earned == 45 * final.sold.get("HYDROCARBON", 0) + 35 * final.sold.get(
        "LIQUID_HYDROGEN", 0)
    assert sales(server, "D1") and server.ships["D1"].location in (GAS, GM)
    earnings = sell_here_cache(store).reader.earnings()
    by_ship = {b.key: b for b in earnings.by_ship}
    assert by_ship["D1"].earned == final.earned  # ledger entries for the extractor and the extraction actor
    assert {b.key: b.earned for b in earnings.by_actor}[final.actor_id] == final.earned
    assert final.rates["D1"] and store.leases() == {}
    view = extraction_view(final)["sites"][0]
    assert view["sale"] == "here" and view["sell_at"] == [GM] and view["store"] is None


async def test_a_mixed_extraction_runs_a_sell_here_site_next_to_a_site_with_a_transport():
    server = sell_here_world()
    state = selling_here([here_site(), mine_site()], transports=("T1",), max_trips=8)
    final, _ = await run_actor(server, StateStore.in_memory(), state, cache=sell_here_cache)
    assert final.status is Status.DONE, final.last_error
    by_ship = {t["ship"]: t["site"] for t in final.trips}
    assert by_ship.get("D1") == GAS and by_ship.get("T1") == AST
    assert {c.split("/")[3] for c in server.calls if c.endswith("/transfer")} <= {"M1", "ST1"}
    assert not any(c.endswith("/transfer") and "/D1/" in c for c in server.calls)
    assert final.sizing["sites"][GAS]["needed"] == 0 and final.sizing["sites"][GAS]["sale"] == "here"


def test_the_check_finds_the_market_on_the_spot_and_refuses_a_site_without_one():
    store = StateStore.in_memory()
    reader = sell_here_cache(store).reader
    now = datetime.now().astimezone()
    assert resolve_sell_at(reader, "X1-TEST", GAS, "SIPHON", now) == [GM]
    with pytest.raises(NoSaleMarket, match="no known market within 10"):
        resolve_sell_at(reader, "X1-TEST", GAS2, "SIPHON", now)
    with pytest.raises(NoSaleMarket, match="survey it first"):
        resolve_sell_at(reader, "X1-TEST", AST, "MINE", now)  # no surveys: its yield is unknown
    with pytest.raises(NoSaleMarket):
        resolve_sell_at(None, "X1-TEST", GAS, "SIPHON", now)
    ranks = {r.waypoint: r for r in rank_sites(reader, "X1-TEST", now, "SIPHON")}
    assert ranks[GAS].market_here == GM and ranks[GAS].sell_here_markets == [GM]
    assert ranks[GAS2].market_here is None and ranks[GAS2].sell_here_markets == []
    with pytest.raises(ValueError, match="no store"):
        SiteSpec(waypoint=GAS, extractors=["D1"], sale="here", sell_at=[GM], store="ST2")
    assert not SiteSpec(waypoint=GAS, sale="best").want_store


def test_a_sell_here_site_needs_no_transport():
    need = site_need(selling_here(), {}, [], here_site(), 10, 40)
    assert need["needed"] == 0 and need["sale_point"] == GM and need["sale"] == "here"


async def test_a_sell_here_cycle_is_crash_safe():
    report = await assert_crash_safe(sell_here_world, selling_here, cache=sell_here_cache)
    assert report.scenarios == 2 * report.reference_calls
