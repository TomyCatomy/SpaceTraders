"""A site's sale mode switched on a running extraction: here, best, transport and auto, from each next cycle."""
import asyncio

import pytest
from support.extraction import A1, B1, GAS, seed
from support.sell_here import GM, here_site, sell_here_world, selling_here

from actors.extraction import ExtractionControl, extraction_view, stop_extraction
from actors.extraction.moves import SetSale
from actors.extraction.sale import _auto
from actors.multi_ship import AllocationError
from harness.crash import assert_crash_safe, make_api, run_actor
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def cheap_here_world():
    """GM's prices crashed (5 each): the best markets are A1 (HYDROCARBON 40) and B1 (LIQUID_HYDROGEN 30)."""
    server = sell_here_world()
    for good in server.waypoints[GM].goods.values():
        good.sell = 5
    return server


def cheap_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), cheap_here_world())


async def wait_until(check, limit: int = 300_000) -> None:
    for _ in range(limit):
        if check():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


def sold_at(state) -> list[str]:
    return [t["at"] for t in state.trips if t["ship"] == "D1"]


async def test_switching_here_best_here_and_to_transports_on_a_running_extraction():
    server = cheap_here_world()
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server))
    async with Supervisor(ctx, store) as supervisor:
        control = ExtractionControl(supervisor, lambda: {})
        state = selling_here(max_trips=None)
        supervisor.add(state)
        live = lambda: supervisor.get(state.actor_id)  # noqa: E731
        await wait_until(lambda: len(sold_at(live())) >= 1)
        assert set(sold_at(live())) == {GM}
        await control.set_sale(state.actor_id, GAS, "best")
        n = len(sold_at(live()))
        await wait_until(lambda: {A1, B1} & set(sold_at(live())[n + 1:]))  # the running cycle ends as built
        await control.set_sale(state.actor_id, GAS, "here")
        n = len(sold_at(live()))
        await wait_until(lambda: len(sold_at(live())) >= n + 2)
        assert sold_at(live())[-1] == GM
        await control.set_sale(state.actor_id, GAS, "transport")  # no transport: it keeps selling here and asks
        n = len(sold_at(live()))
        await wait_until(lambda: len(sold_at(live())) >= n + 2)
        view = extraction_view(live())["sites"][0]
        assert view["sale"] == "transport" and view["using"] == "here" and view["no_transport"]
        assert live().transports_wanted == 1 and view["prices"]["HYDROCARBON"]["here"] == 5
        with pytest.raises(AllocationError):
            await control.set_sale(state.actor_id, "NOWHERE", "here")
        await supervisor.update(state.actor_id, stop_extraction)
        supervisor.nudge(state.actor_id)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert store.leases() == {}


def test_set_sale_on_the_state():
    s = selling_here()
    SetSale(GAS, "transport")(s)
    assert s.sites[0].sale == "transport" and s.sites[0].sell_at == [GM]
    s.sites[0].store = "ST2"
    with pytest.raises(AllocationError, match="no store"):
        SetSale(GAS, "here")(s)
    with pytest.raises(AllocationError, match="sale must be"):
        SetSale(GAS, "sometimes")(s)


def test_auto_picks_here_unless_transports_net_far_more_and_never_best():
    found = ["HYDROCARBON", "LIQUID_HYDROGEN"]
    here, crashed = {"HYDROCARBON": 45, "LIQUID_HYDROGEN": 35}, {"HYDROCARBON": 5, "LIQUID_HYDROGEN": 5}
    assert _auto(here, {"HYDROCARBON": 50, "LIQUID_HYDROGEN": 40}, found) == "here"  # 14% more: not enough
    assert _auto(crashed, {"HYDROCARBON": 38, "LIQUID_HYDROGEN": 28}, found) == "transport"
    assert _auto({}, {"HYDROCARBON": 38}, found) == "transport"


async def test_auto_turns_to_the_transport_when_the_local_price_crashed():
    state = selling_here([here_site(sale="auto")], transports=("T1",), max_trips=2)
    final, _ = await run_actor(cheap_here_world(), StateStore.in_memory(), state, cache=cheap_cache)
    assert final.status is Status.DONE, final.last_error
    assert {t["ship"] for t in final.trips} == {"T1"} and final.sale_view[GAS]["using"] == "transport"


def switched() -> object:
    """The first cycle after a switch from here to best: D1 at GAS with a full hold, the last choice still here."""
    state = selling_here([here_site(sale="best")])
    state.sale_view = {GAS: {"using": "here", "no_transport": False}}
    return state


def switched_world():
    server = cheap_here_world()
    server.ships["D1"].cargo = {"HYDROCARBON": 4, "LIQUID_HYDROGEN": 4}
    return server


async def test_the_first_cycle_after_a_switch_is_crash_safe():
    report = await assert_crash_safe(switched_world, switched, cache=cheap_cache)
    assert report.scenarios == 2 * report.reference_calls
