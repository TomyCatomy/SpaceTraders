"""HQ and the gates: the jump-gate view, a trip through the gate, cross-system trade, buying ships over there."""
from support.hq import running_hq
from support.jump import G1, G2, HOME, M1, M2, seed_gates, two_systems

import actors.buy_ships  # noqa: F401  (registers the buy_ships kind, as HQ's import_actor_modules does)
from runtime.state import Status


async def test_hq_shows_the_gate_and_its_jump_costs():
    async with running_hq(server=two_systems()) as hq:
        assert (await hq.http.get(f"/systems/{HOME}/jump-gate")).json()["gate"] is None  # nothing cached yet
        seed_gates(hq.cache, hq.server)
        body = (await hq.http.get(f"/systems/{HOME}/jump-gate", params={"cooldown": 900})).json()
        assert (body["gate"], body["under_construction"]) == (G1, False)
        nb = body["connections"][0]
        assert (nb["gate"], nb["system"], nb["under_construction"], nb["jump_price"], nb["cooldown"]) == (
            G2, "X1-NB", False, 5_000, 900)


async def test_hq_sends_a_ship_through_the_gate():
    async with running_hq(server=two_systems()) as hq:
        started = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": M1,
                                                      "allow_jump": True})
        assert started.status_code == 201, started.text
        await hq.settle()
        assert hq.server.ships["SHIP-1"].location == M1 and hq.server.jumps == [("SHIP-1", G1, G2)]


async def test_hq_assigns_a_station_in_another_system():
    async with running_hq(server=two_systems()) as hq:
        started = await hq.http.post("/ships/SHIP-1/assign", json={"job": "station",
                                                                    "params": {"waypoint": M2, "jump": True}})
        assert started.status_code == 201, started.text
        await hq.settle()
        assert hq.server.ships["SHIP-1"].location == M2 and len(hq.server.jumps) == 1


async def test_hq_assigns_a_cross_system_trade():
    async with running_hq(server=two_systems()) as hq:
        seed_gates(hq.cache, hq.server)
        refused = await hq.http.post("/ships/SHIP-1/assign", json={"job": "trade", "params": {}})
        assert refused.status_code >= 400  # nothing pays inside the home system
        started = await hq.http.post("/ships/SHIP-1/assign", json={"job": "trade", "params": {"cross_system": True}})
        assert started.status_code == 201, started.text
        await hq.settle()
        trade = hq.dispatcher.actor(started.json()["actor_id"])
        assert trade["status"] == Status.DONE and trade["history"][0]["sell_market"] == M1


async def test_hq_buys_ships_at_a_shipyard_in_another_system():
    server = two_systems(credits=300_000)
    server.add_shipyard(M2, "SHIP_MINING_DRONE", price=40_000)
    async with running_hq(server=server) as hq:
        started = await hq.http.post("/actors", json={"kind": "buy_ships", "order": {"SHIP_MINING_DRONE": 1},
                                                      "ship": "SHIP-1", "shipyard": M2, "allow_jump": True})
        assert started.status_code == 201, started.text
        await hq.settle()
        assert [s.location for s in server.ships.values() if s.symbol.startswith("TESTER")] == [M2]
