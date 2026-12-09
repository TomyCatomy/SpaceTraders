"""The HQ ship order routes: `POST /ships/buy` and `GET /ships/orders`."""
import support.multi_ship  # noqa: F401  (registers the test_pool_hold actor)
from support.allocation import HOLD
from support.buy_and_hand import STAY_A1, TRAP, bought, holders, to_y2, until
from support.buy_ships import MINER, Y1, world
from support.dispatcher import policy
from support.hq import running_hq

ORDER = {"ship_type": MINER, "shipyard": Y1, "ship": "SHIP-1"}


async def test_order_a_ship_for_a_job_and_follow_the_order():
    async with running_hq(world(), policy(TRAP)) as hq:
        response = await hq.http.post("/ships/buy", json={**ORDER, "then": STAY_A1, "max_price": 50_000})
        assert response.status_code == 201, response.text
        actor_id = response.json()["actor_id"]
        [open_order] = (await hq.http.get("/ships/orders")).json()
        assert open_order["actor_id"] == actor_id and open_order["status"] == "RUNNING"
        assert open_order["then"] == STAY_A1 and open_order["max_unit_price"] == 50_000
        await until(lambda: hq.dispatcher.orders() == [] and not hq.dispatcher._dispatcher_state().handovers)
        assert (await hq.http.get("/ships/orders")).json() == []
        [done] = (await hq.http.get("/ships/orders", params={"finished": "true"})).json()
        [ship] = done["bought"]
        assert done["status"] == "DONE" and ship["handed"]["to"] == "job" and ship["handed"]["job"] == "stay"
        assert ship["symbol"] == bought(hq.server)[0] and ship["released"] and done["handing"] == []
        assert holders(hq.supervisor, ship["symbol"]) == ["stay"]
        assert not to_y2(hq.supervisor.store, ship["symbol"])


async def test_a_ship_too_dear_is_skipped():
    async with running_hq(world(), policy(TRAP)) as hq:
        response = await hq.http.post("/ships/buy", json={**ORDER, "then": {"hold": True}, "max_price": 10_000})
        assert response.status_code == 201
        await until(lambda: hq.dispatcher.orders() == [])
        [done] = (await hq.http.get("/ships/orders", params={"finished": True})).json()
        assert done["bought"] == [] and "max_unit_price" in done["skipped"][MINER] and bought(hq.server) == []


async def test_bad_orders_are_refused_with_their_status():
    async with running_hq(world(), policy(TRAP)) as hq:
        pool = (await hq.http.post("/pools", json={"template": HOLD, "ships": ["SHIP-2"]})).json()["actor_id"]
        cases = [({"then": {"job": "no_such_job"}}, 422), ({"then": {"actor": "nope"}}, 404),
                 ({"then": {"actor": hq.dispatcher.actor_id}}, 409), ({"then": {"actor": pool, "role": "store"}}, 422),
                 ({"count": 2, "then": [{"hold": True}]}, 422), ({"then": {"hold": False}}, 422),
                 ({"ship": "SHIP-9"}, 404)]
        for body, code in cases:
            response = await hq.http.post("/ships/buy", json={**ORDER, **body})
            assert response.status_code == code, (body, response.text)
        assert (await hq.http.get("/ships/orders", params={"finished": True})).json() == []
        ok = await hq.http.post("/ships/buy", json={**ORDER, "then": {"actor": pool}})
        assert ok.status_code == 201
        busy = await hq.http.post("/ships/buy", json={**ORDER, "ship": "SHIP-2", "then": {"hold": True}})
        assert busy.status_code == 409  # one order at a time
