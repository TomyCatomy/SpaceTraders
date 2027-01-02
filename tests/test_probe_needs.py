"""Probes per system: none where only fuel is traded, spare ones move instead of new ones, orders run side by side."""
import pytest
from support.explore import A, B, H, chain, fan, running, sql_cache, until, world

from actors.buy_ships import BuyShipsState
from actors.explore import ExploreState, Step
from actors.fetch import FetchMarketState, FetchWaypointsState
from actors.scout import probe_need
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.store import StateStore


def fuel_only(server: FakeServer, system: str) -> None:
    """`system`'s market trades FUEL and nothing else."""
    server.waypoints[f"{system}-M"].goods.clear()  # FUEL is sold there all the same


async def read(server: FakeServer, system: str):
    store = StateStore.in_memory()
    cache = sql_cache(store)
    await run_actor(server, store, FetchWaypointsState(system=system, max_age=None), cache=lambda _: cache)
    for waypoint in cache.reader.waypoints(system).value:
        if any(t.symbol == "MARKETPLACE" for t in waypoint.traits or []):
            state = FetchMarketState(system=system, waypoint=waypoint.symbol, max_age=None)
            server.add_ship(f"S{waypoint.symbol}", waypoint.symbol, status="DOCKED")
            await run_actor(server, store, state, cache=lambda _: cache)
    return cache.reader


async def test_a_system_trading_nothing_but_fuel_needs_no_probe_and_others_as_many_as_the_way_takes():
    server = world({H: [A], A: [H]}, markets={H: 3})
    assert probe_need(await read(server, A), A, 1800) == 1
    reader = await read(server, H)
    assert probe_need(reader, H, 1800) == 1 and probe_need(reader, H, 1) == 1  # nothing to trade inside it
    server.add_good(f"{H}-M2", "COPPER", price=10)
    server.add_good(f"{H}-M3", "COPPER", type="IMPORT", price=20)
    assert probe_need(await read(server, H), H, 1) > 1


@pytest.mark.parametrize("good", ["ANTIMATTER", "HYDROCARBON"])
async def test_a_system_trading_antimatter_or_hydrocarbon_needs_a_probe(good):
    server = world({H: [A], A: [H]}, markets={H: 1})
    fuel_only(server, H)
    server.add_good(f"{H}-M", good, price=10)
    assert probe_need(await read(server, H), H, 1800) == 1


async def test_orders_in_two_systems_run_at_once_and_each_counts_only_its_own_ships():
    one = BuyShipsState(order={"SHIP_PROBE": 2}, system=A, local=True)
    other = BuyShipsState(order={"SHIP_PROBE": 2}, system=B, local=True)
    assert not one.claims() & other.claims()
    assert one.claims() == BuyShipsState(order={"SHIP_PROBE": 1}, system=A, local=True).claims()


async def test_an_older_store_loses_the_cap_of_four_and_keeps_its_running_order():
    old = ExploreState(probes=["P1"]).model_dump()
    del old["reread_age"]
    old |= {"max_probes": 4, "buying": "P1", "fleet": {"P1": {"ship": "P1", "system": H, "role": "stay",
                                                            "supply": 3}}}
    state = ExploreState.model_validate(old)
    assert state.max_probes == 5 and state.fleet["P1"].ordering == 3


async def test_more_than_four_probes_are_bought_in_one_order():
    names = [f"X1-N{n}" for n in range(6)]
    server = world({H: names, **{name: [H] for name in names}})
    async with running(server) as (supervisor, _):
        explore = ExploreState(probes=["P1"], handover=False, keep_scouting=False)
        supervisor.add(explore)
        final = await supervisor.wait(explore.actor_id)
    assert final.bought == 6 and sorted(final.systems) == sorted([H, *names])


async def test_a_probe_of_a_fuel_only_system_is_parked_and_none_is_bought_for_it():
    server = chain()
    fuel_only(server, A)
    async with running(server) as (supervisor, _):
        explore = ExploreState(probes=["P1"], handover=False)
        supervisor.add(explore)

        def done() -> bool:
            state = supervisor.get(explore.actor_id)
            return len(state.systems) == 4 and all(p.step is Step.SETTLED for p in state.fleet.values())
        await until(done)
        state = supervisor.get(explore.actor_id)
    assert len(state.fleet) <= 4  # never a second probe for a system


async def test_exploring_past_a_fuel_only_system_is_crash_safe():
    def server() -> FakeServer:
        found = fan()
        fuel_only(found, A)
        return found

    await assert_crash_safe(server, lambda: ExploreState(probes=["P1"], handover=False, keep_scouting=False),
                            cache=sql_cache)
