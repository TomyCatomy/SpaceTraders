"""A transport site with a market next to it sells there while no transport is at hand; states saved with a store."""
from support.extraction import GAS, extraction, gas_site, seed, seeded_cache, world
from support.sell_here import GM, sell_here_world

from actors.extraction import ExtractionState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def near_market(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), sell_here_world())


def slow_transport(speed: int) -> FakeServer:
    server = sell_here_world()
    server.ships["T1"].speed = speed
    return server


def state() -> ExtractionState:
    return extraction([gas_site()], max_trips=2)


def transfers(server: FakeServer) -> list[str]:
    return [c for c in server.calls if c.endswith("/transfer")]


async def test_an_extractor_sells_next_door_while_the_transport_is_far_off():
    server = slow_transport(1)
    final, _ = await run_actor(server, StateStore.in_memory(), state(), cache=near_market)
    assert final.status is Status.DONE, final.last_error
    assert final.sites[0].sell_at == [GM] and final.sites[0].sale == "transport"
    assert "D1" in {t["ship"] for t in final.trips}


async def test_an_extractor_hands_over_to_a_transport_that_is_due_in_time():
    server = slow_transport(100)
    final, _ = await run_actor(server, StateStore.in_memory(), state(), cache=near_market)
    assert final.status is Status.DONE, final.last_error
    assert transfers(server) and "T1" in {t["ship"] for t in final.trips}


def with_store() -> ExtractionState:
    """As saved before sites lost their stores: ST2 parked at GAS with cargo aboard."""
    saved = extraction([gas_site()], max_trips=2).model_dump(mode="json")
    saved["sites"][0] |= {"store": "ST2", "want_store": True}
    return ExtractionState.model_validate(saved)


def stored_world() -> FakeServer:
    server = world(transport_hold=8)
    server.ships["ST2"].location, server.ships["ST2"].status = GAS, "IN_ORBIT"
    server.ships["ST2"].cargo = {"HYDROCARBON": 10}
    return server


def test_a_saved_store_becomes_a_leaving_transport_that_still_sells():
    loaded = with_store()
    assert loaded.transports == ["T1", "ST2"] and loaded.leaving == {"ST2": None} and loaded.selling_off == ["ST2"]
    assert "ship:ST2" in loaded.claims()


async def test_a_former_store_sells_its_cargo_once_and_is_free():
    server = stored_world()
    final, _ = await run_actor(server, StateStore.in_memory(), with_store(), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert not server.ships["ST2"].cargo and "ST2" in final.released and final.transports == ["T1"]
    assert "POST /my/ships/ST2/sell" in server.calls and "POST /my/ships/ST2/jettison" not in server.calls


async def test_emptying_a_former_store_is_crash_safe():
    def compare(snapshot: dict) -> dict:  # what the running parts hold depends on timing
        return {"ST2": snapshot["cargo"]["ST2"]}

    await assert_crash_safe(stored_world, with_store, cache=seeded_cache, compare=compare, extra_actors=1)
