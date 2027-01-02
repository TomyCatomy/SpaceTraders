"""A yard more than three jumps away (live: the only bulk freighter seller was seven from home): an order that may go
any distance buys there and brings the ship back; `station` with `stay` gets a probe there to stay."""
from typing import Any

from pydantic import TypeAdapter
from support.buy_and_hand import order_done, until
from support.dispatcher import policy, settle

import actors.stay  # noqa: F401 - registers the stay job
from actors.buy_ships import BuyShipsState
from actors.dispatcher import Dispatcher
from actors.fetch import FetchJumpGateState, FetchShipyardState, FetchWaypointsState
from actors.jump import JumpLink, jump_path
from actors.operations.running import actor_view
from actors.station import StationState
from actors.stay import StayState
from harness.crash import make_api
from harness.fake_server import FakeServer
from models.systems.jump_gate import JumpGate
from models.systems.shipyard import Shipyard
from models.systems.waypoint import Waypoint
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.control import BuyShipsOrder, StartOperation
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from scripts.common.api import RunningActor
from scripts.expand.growth.probes_near import covered

MINER = "SHIP_MINING_DRONE"
SYSTEMS = [f"X1-S{i}" for i in range(6)]
HOME_A, FAR_YARD = "X1-S0-A1", "X1-S5-Y1"
GATES = [f"{s}-G" for s in SYSTEMS]


def chain() -> FakeServer:
    """Six systems in a row, gates built; only X1-S5 (five jumps from SHIP-1) sells."""
    server = FakeServer(credits=500_000)
    server.add_waypoint(HOME_A, 0, 0)
    server.add_waypoint(FAR_YARD, 10, 0)
    for i, gate in enumerate(GATES):
        server.add_gate(gate, 0, 0, GATES[max(0, i - 1):i] + GATES[i + 1:i + 2])
        server.add_good(gate, "ANTIMATTER", "EXCHANGE", price=5_000, volume=1)
    server.add_shipyard(FAR_YARD, MINER, price=20_000)
    server.add_ship("SHIP-1", HOME_A)
    return server


def seed(cache: SqlFetchCache, server: FakeServer) -> SqlFetchCache:
    if cache.reader.shipyards("X1-S5"):
        return cache
    now = FakeClock().now()
    for i, system in enumerate(SYSTEMS):
        found = [Waypoint.model_validate(server._waypoint_json(w)) for s, w in server.waypoints.items()
                 if s.startswith(system + "-")]
        cache.store(FetchWaypointsState(system=system, result=found, fetched_at=now, total=len(found), complete=True))
        gate = JumpGate(symbol=GATES[i], connections=server.waypoints[GATES[i]].connections)
        cache.store(FetchJumpGateState(system=system, waypoint=GATES[i], result=gate, fetched_at=now))
    probe = server.add_ship("PROBE-X", FAR_YARD, fuel=0, fuel_capacity=0)
    shipyard = Shipyard.model_validate(server._shipyard({}, FAR_YARD).json()["data"])
    del server.ships[probe.symbol]
    cache.store(FetchShipyardState(system="X1-S5", waypoint=FAR_YARD, result=shipyard, fetched_at=now))
    return cache


async def run(command, done) -> tuple[FakeServer, list, list]:
    server, store = chain(), StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server))
    async with Supervisor(ctx, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        result = await dispatcher.execute(command)
        assert result.ok, result.error
        await until(lambda: done(server, supervisor, dispatcher), limit=200_000)
        return server, dispatcher.orders(finished=True), supervisor.running()


def stays(server, supervisor, dispatcher) -> bool:
    """A ship stays, and every trip or order that led there has ended."""
    running = supervisor.running()
    return any(isinstance(a, StayState) and a.parked() for a in running) and not any(
        isinstance(a, (StationState, BuyShipsState)) for a in running)


def bought(server: FakeServer) -> list:
    return [s for s in server.ships.values() if s.symbol.startswith("TESTER")]


async def test_by_default_a_yard_five_jumps_away_is_not_reached():
    _, [view], _ = await run(BuyShipsOrder(ship_type=MINER), lambda s, sup, d: order_done(d))
    assert view["bought"] == [] and view["skipped"] == {MINER: "not sold in X1-TEST"}


async def test_an_order_for_any_distance_buys_there_and_brings_the_ship_back():
    command = BuyShipsOrder(ship_type=MINER, delivery=True, max_jumps=1_000, then=[
        {"job": "station", "params": {"waypoint": HOME_A, "jump": True}}])
    server, [view], _ = await run(command, lambda s, sup, d: order_done(d) and [
        x.location for x in bought(s)] == [HOME_A])
    assert view["yards"] == {MINER: FAR_YARD} and view["spent"] == 20_000
    [ship] = bought(server)
    assert [j[2] for j in server.jumps if j[0] == ship.symbol] == GATES[4::-1]


async def test_a_station_stay_five_jumps_away_travels_and_stays():
    params = {"waypoint": FAR_YARD, "jump": True, "then": {"job": "station", "params": {
        "waypoint": FAR_YARD, "stay": True, "unique": True}}}
    command = StartOperation(kind="station", ships={"ship": ["SHIP-1"]}, params=params)


    server, _, running = await run(command, stays)
    assert server.ships["SHIP-1"].location == FAR_YARD
    seen = [RunningActor.model_validate(actor_view(a)) for a in running]
    assert covered(seen) == {FAR_YARD: "SHIP-1"}


async def test_a_ship_bought_far_off_for_a_stay_elsewhere_travels_and_stays():
    command = BuyShipsOrder(ship_type=MINER, delivery=True, deliver_to=HOME_A, max_jumps=1_000, then=[
        {"job": "station", "params": {"waypoint": HOME_A, "stay": True, "unique": True, "jump": True}}])


    server, _, _ = await run(command, stays)
    assert [s.location for s in bought(server)] == [HOME_A]


async def test_the_observation_shows_who_is_on_the_way_to_a_stay():
    then = {"job": "station", "params": {"waypoint": FAR_YARD, "stay": True}}
    trip = StationState(ship="SHIP-1", dest=FAR_YARD, then=then, info={})
    order = BuyShipsState(order={MINER: 1}, then=[then])
    for state, ship in ((trip, "SHIP-1"), (order, None)):
        seen = RunningActor.model_validate(TypeAdapter(dict[str, Any]).dump_python(actor_view(state), mode="json"))
        assert covered([seen]) == {FAR_YARD: ship}


def test_a_large_max_jumps_ends_where_the_links_do():
    links = [JumpLink(origin=a, dest=b) for a, b in zip(GATES, GATES[1:])]
    assert len(jump_path(links, "X1-S0", "X1-S5", 10**9)) == 5 and jump_path(links, "X1-S0", "X1-NONE", 10**9) is None
