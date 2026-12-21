"""`AddMembers` with `buy` entries: ships bought into a running operation (the startup script's refill), and the site
told apart by mode when an extraction has two `auto` sites."""
import pytest
from pydantic import ValidationError
from support.buy_and_hand import bought, dispatcher_state, until
from support.buy_ships import A1, HAULER, Y2, world
from support.hq import running_hq
from support.trade import seed

from actors.operations import Slot, job_params
from runtime.control import AddMembers, BuyDetail

BUY = BuyDetail(type=HAULER, shipyard=Y2, credit_reserve=1_000)


def priced():
    server = world()
    server.add_good(A1, "COPPER", "EXPORT", price=50, volume=10)  # a lone market: priced, but no route pays
    return server


async def test_ships_bought_into_a_running_pool_join_it_and_the_order_is_recorded_with_the_operation():
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        started = await hq.http.post("/operations", json={"kind": "trade", "ships": {"ship": ["SHIP-1"]}})
        operation = started.json()["id"]
        result = await hq.dispatcher.execute(AddMembers(operation_id=operation, buy=[BUY]))
        assert result.ok and result.actor_ids[0] == operation and len(result.actor_ids) == 2
        assert dispatcher_state(hq.dispatcher).operation_orders[operation] == result.actor_ids[1:]
        await until(lambda: len(hq.supervisor.get(operation).ships) == 2)
        assert hq.supervisor.get(operation).ships[1] == bought(server)[0]
        await until(lambda: not hq.dispatcher.orders() and not dispatcher_state(hq.dispatcher).handovers)


async def test_a_refused_buy_orders_nothing():
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        result = await hq.dispatcher.execute(AddMembers(operation_id="nope", buy=[BUY]))
        assert not result.ok and result.code == "unknown_operation"
        assert not hq.dispatcher.orders() and bought(server) == []


def test_an_add_needs_ships_or_a_buy_entry():
    with pytest.raises(ValidationError):
        AddMembers(operation_id="x")


def test_two_auto_sites_are_told_apart_by_the_mode_of_each_ships_entry():
    slots = {"extractor": [Slot("M1", "auto", "MINE"), Slot("S1", "auto", "SIPHON")],
             "store": [Slot("H1", "auto", "SIPHON")], "surveyor": [Slot("V1", "auto", "MINE")],
             "transport": [Slot("T1")]}
    params = {"sites": [{"waypoint": "auto", "mode": "MINE"}, {"waypoint": "auto", "mode": "SIPHON"}]}
    lead, named = job_params("extraction", params, slots)
    mine, gas = named["sites"]
    assert lead == "M1" and named["transports"] == ["T1"]
    assert (mine["extractors"], mine.get("store"), mine["surveyor"]) == (["M1"], None, "V1")
    assert (gas["extractors"], gas["store"], gas.get("surveyor")) == (["S1"], "H1", None)
