"""The `supply_market` kind through `POST /operations`: listed, several at once, live params, validated params."""
from support.buy_ships import A1, world
from support.hq import running_hq

import actors.supply_market  # noqa: F401 - registers the supply_market job

BODY = {"kind": "supply_market", "ships": {"command": ["SHIP-1"]},
        "params": {"market": A1, "good": "COPPER", "units": 1_000_000, "max_loss_per_unit": 100}}


def supply_world():
    """The buy_ships world with COPPER for sale at A1, far more wanted than the plan can buy while the test looks."""
    server = world()
    server.add_ship("SHIP-3", A1)
    server.add_good(A1, "COPPER", "EXPORT", price=50, volume=10)
    return server


async def post(hq, body: dict, status: int = 201):
    response = await hq.http.post("/operations", json=body)
    assert response.status_code == status, response.text
    return response.json()


async def test_the_kind_is_listed_with_its_roles_params_and_live_params():
    async with running_hq(supply_world()) as hq:
        kinds = {k["kind"]: k for k in (await hq.http.get("/operations/kinds")).json()}
        kind = kinds["supply_market"]
        assert kind["startable"] and kind["limits"] == [] and set(kind["roles"]) == {"command", "buyer"}
        assert kind["live_params"] == [
            "max_loss_per_unit", "max_total_loss", "max_unit_price", "route_trade", "wind_down"]
        assert {"market", "good", "units", "source", "max_loss_per_unit", "max_total_loss"} <= set(
            kind["params_schema"]["properties"])


async def test_several_may_run_and_each_is_an_operation_of_its_kind():
    async with running_hq(supply_world()) as hq:
        first = await post(hq, BODY)
        other = {**BODY["params"], "good": "IRON"}
        second = await post(hq, {**BODY, "ships": {"command": ["SHIP-3"]}, "params": other})
        plan = hq.supervisor.get(first["id"])
        assert first["kind"] == second["kind"] == "supply_market" and first["id"] != second["id"]
        assert plan.kind == "supply_plan" and plan.market == A1 and plan.units == 1_000_000 and plan.ship == "SHIP-1"
        assert first["params"]["market"] == A1 and first["params"]["max_loss_per_unit"] == 100
        assert "Supply market" in first["title"] and A1 in first["title"]


async def test_live_params_change_while_it_runs_and_others_are_refused():
    async with running_hq(supply_world()) as hq:
        view = await post(hq, BODY)
        paused = await hq.http.post(f"/operations/{view['id']}/pause")
        assert paused.status_code == 200, paused.text  # held open
        patch = await hq.http.patch(f"/operations/{view['id']}", json={"params": {"max_total_loss": 900,
                                                                                 "max_loss_per_unit": 9}})
        assert patch.status_code == 200, patch.text
        plan = hq.supervisor.get(view["id"])
        assert (plan.max_total_loss, plan.max_loss_per_unit) == (900, 9)
        refused = await hq.http.patch(f"/operations/{view['id']}", json={"params": {"units": 5}})
        assert refused.status_code == 422 and "cannot change while" in refused.text


async def test_params_are_validated():
    async with running_hq(supply_world()) as hq:
        for params in ({"good": "COPPER", "units": 5}, {**BODY["params"], "units": 0},
                       {**BODY["params"], "source": "steal"}, {**BODY["params"], "colour": "red"}):
            assert (await hq.http.post("/operations", json={**BODY, "params": params})).status_code == 422
