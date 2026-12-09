"""Cheapest source with `then` / `deliver_to` elsewhere: the bought ship gets there (a station trip), and `delivery`
weighs the trips against the price."""
from support.buy_and_hand import order_done, until
from support.cheapest import A1, FAR, G1, G2, G3, MINER, Y1, Y3, dispatching, new_ships, three_systems

from actors.buy_ships import Target, delivered, order_targets, then_target
from actors.jump import JumpLink
from runtime.control import BuyShipsOrder
from runtime.state import HandActor, HandHold, HandJob
from runtime.store import StateStore

STATION_A1 = {"job": "station", "params": {"waypoint": A1}}


async def buy(command: BuyShipsOrder, dest: str):
    """Run the order under a dispatcher until it is done and the bought ship is docked at `dest`."""
    server, store = three_systems(), StateStore.in_memory()
    async with dispatching(server, store) as (supervisor, dispatcher):
        result = await dispatcher.execute(command)
        assert result.ok, result.error
        await until(lambda: order_done(dispatcher) and list(new_ships(server).values()) == [dest]
                    and server.ships[next(iter(new_ships(server)))].status == "DOCKED", limit=200_000)
        [view] = dispatcher.orders(finished=True)
    return server, view


async def test_a_ship_bought_two_jumps_away_flies_back_to_its_station_job():
    server, view = await buy(BuyShipsOrder(ship_type=MINER, then=STATION_A1), A1)
    [ship] = new_ships(server)
    assert view["yards"] == {MINER: Y3} and view["targets"] == [{"system": "X1-TEST", "waypoint": A1}]
    assert server.jumps == [("SHIP-1", G1, G2), ("SHIP-1", G2, G3), (ship, G3, G2), (ship, G2, G1)]
    then = view["bought"][0]["then"]
    assert then == {"job": "station", "params": {"waypoint": A1, "jump": True, "via": [G2, G1]}}
    assert view["bought"][0]["handed"]["job"] == "station"


async def test_delivery_buys_the_dearer_ship_next_door():
    server, view = await buy(BuyShipsOrder(ship_type=MINER, then=STATION_A1, delivery=True), A1)
    assert view["yards"] == {MINER: Y1} and server.jumps == [] and view["spent"] == 60_000
    ranked = view["sources"][MINER]
    assert [c["shipyard"] for c in ranked] == [Y1, "X1-NB-M2", Y3]
    assert ranked[0]["total"] == 60_000 + _cost(ranked[0]["presence_trip"]) + _cost(ranked[0]["delivery_trip"])
    assert ranked[2]["delivery_trip"]["jumps"] == 2 and ranked[2]["total"] > ranked[0]["total"]


async def test_without_time_value_the_far_yard_wins_and_deliver_to_wraps_a_station_trip():
    command = BuyShipsOrder(ship_type=MINER, delivery=True, deliver_to=Y1, time_value=0)
    server, view = await buy(command, Y1)  # 20,000 + four jumps (20,000) + fuel < 60,000
    assert view["yards"] == {MINER: Y3} and view["time_value"] == 0
    then = view["bought"][0]["then"]
    assert then == {"job": "station", "params": {"waypoint": Y1, "jump": True, "via": [G2, G1]}}


def _cost(leg: dict) -> int:
    return leg["antimatter"] + leg["fuel"] + leg["time_credits"]


def test_targets_come_from_then_or_deliver_to():
    site = HandActor(actor="ext-1", role="transport", site=Y3)
    sites = HandJob(job="extraction", params={"sites": [{"waypoint": Y3, "extractors": []}]})
    assert then_target(site, None, {}) == then_target(sites, None, {}) == Target(system=FAR, waypoint=Y3)
    assert then_target(HandHold(hold=True), None, {}) is None and then_target(None, None, {}) is None
    assert order_targets([HandHold(hold=True), site], A1, None, {}) == [Target(system="X1-TEST", waypoint=A1)] * 2


def test_receivers_in_the_yards_system_travel_themselves():
    links = [JumpLink(origin=a, dest=b) for a, b in [(G1, G2), (G2, G1), (G2, G3), (G3, G2)]]
    job = HandJob(job="trade", params={"waypoint": A1})
    near = Target(system="X1-TEST", waypoint=A1)
    assert delivered(job, near, Y1, links, 3, explicit=False) == job
    wrapped = delivered(job, near, Y3, links, 3, explicit=False)
    assert wrapped.params == {"waypoint": A1, "jump": True, "via": [G2, G1],
                              "then": {"job": "trade", "params": {"waypoint": A1}}}
    assert delivered(None, near, Y1, links, 3, explicit=True).params == {"waypoint": A1}
    assert delivered(job, near, Y3, links, 1, explicit=False) == job  # no known way: as is
