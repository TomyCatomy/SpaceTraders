"""The start door (`POST /operations`): kinds with their schema, starting each sort of kind, and every refusal code."""
from support.buy_ships import A1, MINER, world
from support.dispatcher import wait_for
from support.hq import running_hq
from support.trade import seed

SHAPE = {"ok", "error_kind", "code", "error", "fix", "blocked_by"}


def priced_world():
    """The buy_ships world with a market at A1 (a lone market: it is priced, but no route pays)."""
    server = world()
    server.add_good(A1, "COPPER", "EXPORT", price=50, volume=10)
    return server


async def start(hq, body: dict, status: int = 201):
    response = await hq.http.post("/operations", json=body)
    assert response.status_code == status, response.text
    return response


async def refused(hq, body: dict, code: str, status: int):
    data = (await start(hq, body, status)).json()
    assert data["code"] == code and data["ok"] is False and SHAPE <= data.keys(), data
    return data


async def test_kinds_carry_their_schema_roles_and_needs():
    async with running_hq(world()) as hq:
        kinds = {k["kind"]: k for k in (await hq.http.get("/operations/kinds")).json()}
        trade = kinds["trade"]
        assert trade["startable"] and trade["run_mode"] == "copies"
        assert trade["params_schema"]["properties"]["min_profit"]["x-live"] is True
        assert trade["params_schema"]["properties"]["cross_system"]["x-live"]
        assert trade["live_params"] == ["burn", "cross_system", "jump_cooldown", "jump_margin", "lookahead",
                                        "max_batches", "max_jumps", "min_profit", "price_max_age"]
        assert trade["roles"]["ship"]["prerequisites"] == {"min_cargo_capacity": 1}
        [need] = trade["needs"]
        assert need["ok"] is False and need["code"] == "no_market_data" and need["fix"]["path"] == "/operations"
        assert kinds["purchase"]["startable"] is False and "mine" not in kinds
        one = (await hq.http.get("/operations/kinds/station")).json()
        assert one["params_schema"]["required"] == ["waypoint"] and one["roles"]["ship"]["max"] == 1
        assert (await hq.http.get("/operations/kinds/nope")).status_code == 404


async def test_station_with_stay_starts_the_stay_job_and_answers_201_with_a_location():
    async with running_hq(world()) as hq:
        body = {"kind": "station", "ships": {"ship": ["SHIP-1"]}, "params": {"waypoint": A1, "stay": True},
                "title": "Park", "labels": ["x"]}
        response = await start(hq, body)
        view = response.json()
        assert response.headers["location"] == f"/operations/{view['id']}"
        assert view["kind"] == "station" and view["actor_kind"] == "stay" and view["title"] == "Park"
        assert view["labels"] == ["x"] and view["origin"]["by"] == "operator"
        assert [m["ship"] for m in view["ships"]] == ["SHIP-1"]
        assert hq.supervisor.get(view["id"]).kind == "stay"
        await wait_for(lambda: str(hq.supervisor.get(view["id"]).phase) == "STAY")
        assert hq.dispatcher.fleet_ship("SHIP-1")["state"] == "working"


async def test_trade_is_a_pool_of_copies_and_its_live_params_change_the_copies():
    server = priced_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        body = {"kind": "trade", "ships": {"ship": ["SHIP-1"]}, "params": {"min_profit": 100}}
        view = (await start(hq, body)).json()
        pool = hq.supervisor.get(view["id"])
        assert pool.kind == "multi_ship" and pool.ships == ["SHIP-1"] and pool.template.min_profit == 100
        await wait_for(lambda: pool.running)
        copy = hq.supervisor.get(next(iter(pool.running.values())))
        assert copy.rounds is None and copy.min_profit == 100
        response = await hq.http.patch(f"/operations/{view['id']}", json={"params": {"min_profit": 7,
                                                                                    "price_max_age": 60}})
        assert response.status_code == 200, response.text
        pool = hq.supervisor.get(view["id"])
        copies = [hq.supervisor.get(c) for c in pool.running.values()]
        assert pool.template.min_profit == 7 and all(c.min_profit == 7 for c in copies if c)
        assert pool.template.price_max_age.total_seconds() == 60
        assert (await hq.http.get(f"/operations/{view['id']}")).json()["params"]["min_profit"] == 7


async def test_bad_requests_are_refused_before_anything_starts():
    async with running_hq(world()) as hq:
        park = {"waypoint": A1, "stay": True}
        station = {"kind": "station", "ships": {"ship": ["SHIP-1"]}, "params": park}
        for kind in ("nope", "mine", "purchase"):
            await refused(hq, {**station, "kind": kind}, "unknown_kind", 422)
        await refused(hq, {**station, "params": {**park, "colour": 1}}, "bad_params", 422)
        await refused(hq, {**station, "params": {"stay": True}}, "bad_params", 422)  # no waypoint
        await refused(hq, {**station, "params": {**park, "then": {"hold": True}}}, "bad_params", 422)
        await refused(hq, {**station, "ships": {"captain": ["SHIP-1"]}}, "bad_params", 422)
        await refused(hq, {**station, "ships": {}}, "bad_params", 422)
        await refused(hq, {**station, "ships": {"ship": ["SHIP-1", {"ship": "SHIP-1"}]}}, "bad_params", 422)
        await refused(hq, {**station, "ships": {"ship": ["SHIP-9"]}}, "unknown_ship", 404)
        await refused(hq, {**station, "ships": {"ship": ["SHIP-1", "SHIP-2"]}}, "role_full", 409)
        contract = {"kind": "contract", "ships": {"command": ["SHIP-1", {"buy": MINER}]}}
        await refused(hq, contract, "role_full", 409)  # `command` takes one ship, bought or not
        await refused(hq, {"kind": "trade", "ships": {"ship": ["SHIP-2"]}}, "prerequisites_not_met", 422)
        assert (await hq.http.get("/operations")).json() == []


async def test_needs_are_refused_with_the_request_that_meets_them():
    async with running_hq(world()) as hq:
        data = await refused(hq, {"kind": "trade", "ships": {"ship": ["SHIP-1"]}}, "no_market_data", 409)
        assert data["fix"][0]["path"] == "/operations" and data["fix"][0]["body"]["kind"] == "scout"
        buy = {"kind": "station", "params": {"waypoint": A1}, "ships": {"ship": [{"buy": "SHIP_NOPE"}]}}
        data = await refused(hq, buy, "no_shipyard", 409)
        assert "SHIP_NOPE" in data["error"] and data["fix"]
        assert (await hq.http.get("/operations")).json() == [] and hq.dispatcher.orders() == []


async def test_a_busy_ship_needs_replace_or_is_in_another_operation():
    server = priced_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        stay = {"kind": "station", "ships": {"ship": ["SHIP-1"]}, "params": {"waypoint": A1, "stay": True}}
        first = (await start(hq, stay)).json()["id"]
        again = {**stay, "params": {"waypoint": A1, "stay": True, "dock": False}}
        data = await refused(hq, again, "needs_replace", 409)
        assert data["blocked_by"] == [first] and data["fix"][0]["body"]["replace"] is True
        assert data["fix"][0]["body"]["params"]["dock"] is False
        second = (await start(hq, {**again, "replace": True})).json()
        assert second["id"] != first and (await hq.http.get(f"/operations/{first}")).json()["status"] == "stopped"
        assert hq.supervisor.get(second["id"]).kind == "stay"
        await hq.http.delete(f"/operations/{second['id']}", params={"release": "true"})
        trade = (await start(hq, {"kind": "trade", "ships": {"ship": ["SHIP-1"]}})).json()["id"]
        data = await refused(hq, again, "ship_in_operation", 409)
        assert data["blocked_by"] == [trade]
        assert {f["path"] for f in data["fix"]} == {"/operations", f"/operations/{trade}/ships/remove",
                                                    f"/operations/{trade}"}  # the first: this start with `take`


async def test_limits_refuse_a_second_explore():
    server = world()
    server.add_ship("SHIP-3", A1, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0, speed=9,
                    cargo_capacity=0)
    async with running_hq(server) as hq:
        first = (await start(hq, {"kind": "explore", "ships": {"probe": ["SHIP-2"]}})).json()["id"]
        assert (await hq.http.post(f"/operations/{first}/pause")).status_code == 200
        data = await refused(hq, {"kind": "explore", "ships": {"probe": ["SHIP-3"]}}, "limit_one_running", 409)
        assert data["blocked_by"] == [first] and data["fix"][0]["path"] == f"/operations/{first}"


async def test_patch_params_refuses_what_is_not_live():
    server = priced_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        op = (await start(hq, {"kind": "trade", "ships": {"ship": ["SHIP-1"]}})).json()["id"]
        for params in ({"max_jumps": 9}, {"nope": 1}, {"min_profit": -5}, {"burn": "maybe"}):
            data = (await hq.http.patch(f"/operations/{op}", json={"params": params})).json()
            assert data["code"] == "bad_params" and SHAPE <= data.keys(), params
        await hq.http.delete(f"/operations/{op}")
        response = await hq.http.patch(f"/operations/{op}", json={"params": {"burn": False}})
        assert response.status_code == 409 and response.json()["code"] == "not_running"
