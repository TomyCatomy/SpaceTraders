"""`{buy}` entries of `POST /operations`: ships bought into an operation, one that exists before its first ship does."""
from support.buy_and_hand import bought, dispatcher_state, until
from support.buy_ships import A1, HAULER, Y2, world
from support.hq import running_hq
from support.trade import seed

from actors.dispatcher import Dispatcher

BUY = {"type": HAULER, "shipyard": Y2}


def priced():
    server = world()
    server.add_good(A1, "COPPER", "EXPORT", price=50, volume=10)  # a lone market: priced, but no route pays
    return server


async def pool_ships(hq, operation: str) -> list[str]:
    return [m["ship"] for m in (await hq.http.get(f"/operations/{operation}/ships")).json()]


async def test_ships_of_ours_and_bought_ones_join_one_operation():
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        body = {"kind": "trade", "ships": {"ship": ["SHIP-1", {"buy": {**BUY, "count": 2}}]}}
        response = await hq.http.post("/operations", json=body)
        assert response.status_code == 201, response.text
        operation = response.json()["id"]
        assert response.json()["ships"][0]["ship"] == "SHIP-1"
        await until(lambda: len(hq.supervisor.get(operation).ships) == 3)
        assert sorted(hq.supervisor.get(operation).ships[1:]) == bought(server)
        await until(lambda: not hq.dispatcher.orders() and not dispatcher_state(hq.dispatcher).handovers)
        assert {hq.dispatcher.fleet_ship(s)["operation_id"] for s in bought(server)} == {operation}
        await until(lambda: dispatcher_state(hq.dispatcher).operation_orders == {})  # the next scan forgets them
        assert dispatcher_state(hq.dispatcher).held == []


async def test_an_operation_with_only_bought_ships_exists_before_the_first_arrives():
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        body = {"kind": "trade", "title": "Haulers", "ships": {"ship": [{"buy": {**BUY, "count": 2}}]}}
        response = await hq.http.post("/operations", json=body)
        assert response.status_code == 201, response.text
        view = response.json()
        operation = view["id"]
        assert view["status"] == "starting" and view["ships"] == [] and view["title"] == "Haulers"
        assert response.headers["location"] == f"/operations/{operation}"
        assert hq.supervisor.get(operation) is None and operation in dispatcher_state(hq.dispatcher).starts
        await until(lambda: hq.supervisor.get(operation) is not None
                    and len(hq.supervisor.get(operation).ships) == 2)
        pool = hq.supervisor.get(operation)  # the first ship built it (kind trade), the second joined it
        assert pool.kind == "multi_ship" and sorted(pool.ships) == bought(server)
        await until(lambda: not dispatcher_state(hq.dispatcher).handovers and not hq.dispatcher.orders())
        shown = (await hq.http.get(f"/operations/{operation}")).json()
        assert shown["status"] in ("running", "waiting") and shown["title"] == "Haulers" and not shown["finished_at"]
        assert shown["started_at"] and dispatcher_state(hq.dispatcher).starts == {}
        assert len([o for o in (await hq.http.get("/operations")).json() if o["kind"] == "trade"]) == 1


async def test_stopping_an_operation_waiting_for_ships_cancels_its_order(monkeypatch):
    async def never(dispatcher, buyer):
        return None  # the first ship is bought but never handed over: the operation has no actor yet
    monkeypatch.setattr(Dispatcher, "_hand_over_from", never)
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        body = {"kind": "trade", "ships": {"ship": [{"buy": {**BUY, "count": 2}}]}}
        operation = (await hq.http.post("/operations", json=body)).json()["id"]
        [order] = dispatcher_state(hq.dispatcher).starts[operation].orders
        await until(lambda: bought(server))
        response = await hq.http.delete(f"/operations/{operation}")
        assert response.status_code == 200, response.text
        shown = (await hq.http.get(f"/operations/{operation}")).json()
        assert shown["status"] == "stopped" and shown["outcome"]["reason"] == "stopped by the operator"
        assert hq.supervisor.get(order).finished and operation not in dispatcher_state(hq.dispatcher).starts
        await until(lambda: bought(server)[0] in dispatcher_state(hq.dispatcher).held)  # the bought ship is held
        assert (await hq.http.delete(f"/operations/{operation}")).status_code == 200  # idempotent


async def test_an_operation_whose_ships_cannot_be_bought_fails():
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        body = {"kind": "trade", "ships": {"ship": [{"buy": {**BUY, "max_price": 10}}]}}
        operation = (await hq.http.post("/operations", json=body)).json()["id"]
        await until(lambda: (hq.dispatcher.operation(operation) or {}).get("status") == "failed")
        shown = (await hq.http.get(f"/operations/{operation}")).json()
        assert "not bought" in shown["outcome"]["reason"] and bought(server) == []
        assert operation not in dispatcher_state(hq.dispatcher).starts
