"""An extraction started with only `{buy}` entries (a site and mode each): the first ship delivered builds it at
that site, the later ones join it, none is left held."""
from support.buy_and_hand import bought, dispatcher_state, until
from support.extraction import A1, AST, GAS, LASER, SIPHON, seed
from support.hq import running_hq
from support.sell_here import GM, sell_here_world

from actors.dispatcher import Dispatcher

AM = "X1-TEST-AM"  # a market beside the asteroid
DRONE, DIGGER = "SHIP_SIPHON_DRONE", "SHIP_MINING_DRONE"


def drone_world():
    server = sell_here_world()
    server.credits = 1_000_000
    server.add_waypoint(AM, 30, 45)
    server.add_good(AM, "IRON_ORE", "IMPORT", price=60, volume=10, sell=50)
    spec = dict(cargo_capacity=8, fuel_capacity=100, speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    server.add_shipyard(A1, DRONE, price=30_000, mounts=(SIPHON,), **spec)
    server.add_shipyard(A1, DIGGER, price=30_000, mounts=(LASER,), **spec)
    return server


async def run(site: str, mode: str, ship_type: str, sale: dict) -> None:
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        buy = {"type": ship_type, "count": 1, "site": site, "mode": mode, "shipyard": A1}
        body = {"kind": "extraction", "params": {"sites": [{"waypoint": site, "mode": mode, **sale}]},
                "ships": {"extractor": [{"buy": dict(buy)}, {"buy": dict(buy)}]}}
        response = await hq.http.post("/operations", json=body)
        assert response.status_code == 201, response.text
        operation = response.json()["id"]
        await until(lambda: (a := hq.supervisor.get(operation)) is not None and len(a.members()) == 2)
        assert {m.ship for m in hq.supervisor.get(operation).members()} == set(bought(server))
        await until(lambda: not dispatcher_state(hq.dispatcher).handovers and not hq.dispatcher.orders())
        assert dispatcher_state(hq.dispatcher).held == []
        sites = (await hq.http.get(f"/operations/{operation}/sites")).json()
        assert {s["waypoint"] for s in sites} == {site}


async def test_two_bought_siphon_drones_start_a_sell_here_extraction():
    await run(GAS, "SIPHON", DRONE, {"sale": "here", "sell_at": [GM]})


async def test_two_bought_mining_drones_start_an_extraction():
    await run(AST, "MINE", DIGGER, {})


async def test_adding_ships_to_an_operation_still_starting_is_a_409_with_a_fix(monkeypatch):
    async def never(dispatcher, buyer):
        return None  # the first ship is not handed over: the operation has no actor yet
    monkeypatch.setattr(Dispatcher, "_hand_over_from", never)
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        buy = {"type": DRONE, "site": GAS, "mode": "SIPHON", "shipyard": A1}
        body = {"kind": "extraction", "params": {"sites": [{"waypoint": GAS, "mode": "SIPHON"}]},
                "ships": {"extractor": [{"buy": buy}]}}
        operation = (await hq.http.post("/operations", json=body)).json()["id"]
        assert hq.supervisor.get(operation) is None
        response = await hq.http.post(f"/operations/{operation}/ships", json={"ships": ["D1"], "role": "extractor"})
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "operation_starting" and response.json()["fix"]


async def test_buy_entries_for_two_ship_types_are_refused_before_anything_is_bought():
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        entries = [{"buy": {"type": t, "site": s, "mode": m, "shipyard": A1}}
                   for t, s, m in ((DRONE, GAS, "SIPHON"), (DIGGER, AST, "MINE"))]
        body = {"kind": "extraction", "ships": {"extractor": entries}}
        response = await hq.http.post("/operations", json=body)
        assert response.status_code == 422 and "one ship order" in response.json()["error"], response.text
        assert bought(server) == [] and not hq.dispatcher.orders()
