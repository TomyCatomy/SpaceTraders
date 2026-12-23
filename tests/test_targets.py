"""Targets (`PATCH /operations/{id}` `target`): refusals, filling from idle ships, then by one purchase at a time."""
import asyncio
from unittest.mock import patch

from support.buy_and_hand import bought, dispatcher_state, until
from support.buy_ships import A1, MINER, Y1, world
from support.hq import running_hq
from support.trade import seed

SHAPE = {"ok", "error_kind", "code", "error", "fix", "blocked_by"}
BUY = {"ship_type": MINER, "shipyard": Y1}


def priced(credits: int = 300_000):
    server = world(credits)
    server.add_ship("SHIP-3", A1)
    server.add_good(A1, "COPPER", "EXPORT", price=50, volume=10)  # a lone market: priced, but no route pays
    return server


async def pool(hq, ships: list[str]) -> str:
    """A trade operation of `ships` (cargo ships: the probe does not fit the role)."""
    seed(hq.cache, hq.server)
    response = await hq.http.post("/operations", json={"kind": "trade", "ships": {"ship": ships}})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def turns(hq, n: int = 400) -> None:
    """Let the dispatcher scan and the actors run for a while (a trade operation is never quiet)."""
    hq.dispatcher.rescan()
    for _ in range(n):
        await asyncio.sleep(0)


async def attention(hq, operation: str) -> list[dict]:
    return [i for i in (await hq.http.get("/overview")).json()["attention"] if i["subject"]["id"] == operation]


def members(hq, operation: str) -> list[str]:
    return sorted(m.ship for m in hq.supervisor.get(operation).members())


async def target(hq, operation: str, body: dict, status: int = 200, code: str | None = None):
    response = await hq.http.patch(f"/operations/{operation}", json={"target": body})
    data = response.json()
    assert response.status_code == status, response.text
    if code:
        assert data["code"] == code and data["ok"] is False and SHAPE <= data.keys(), data
    return data


async def test_every_refusal_has_its_code():
    server = priced()
    async with running_hq(server) as hq:
        operation = await pool(hq, ["SHIP-1"])
        await target(hq, "nope", {"ships": 2}, 404, "unknown_operation")
        await target(hq, operation, {"ships": -1}, 422, "bad_target")
        await target(hq, operation, {"ships": 2, "extra": 1}, 422, "bad_target")
        await target(hq, operation, {"buy": {**BUY}}, 422, "bad_target")  # a purchase for what number?
        await target(hq, operation, {"roles": {"captain": 1}}, 422, "bad_target")
        await target(hq, operation, {"ships": 2, "buy": {"ship_type": MINER}}, 409, "no_shipyard")
        response = await hq.http.post("/operations", json={"kind": "station", "ships": {"ship": ["SHIP-3"]},
                                                           "params": {"waypoint": Y1, "stay": True}})
        station = response.json()["id"]
        await target(hq, station, {"ships": 2}, 409, "role_not_live")
        await hq.http.delete(f"/operations/{operation}")
        await target(hq, operation, {"ships": 2}, 409, "not_running")
        assert (await hq.http.get(f"/operations/{operation}")).json()["target"] is None


async def test_a_shortfall_is_filled_from_idle_ships_first_and_the_target_can_be_removed():
    async with running_hq(priced()) as hq:
        operation = await pool(hq, ["SHIP-1"])
        view = (await hq.http.patch(f"/operations/{operation}", json={"target": {"ships": 2}})).json()
        assert view["target"]["ships"] == 2
        await turns(hq)
        assert sorted(members(hq, operation)) == ["SHIP-1", "SHIP-3"]
        shown = (await hq.http.get(f"/operations/{operation}")).json()["target"]
        assert shown["members"] == 2 and shown["shortfall"] == {} and shown["message"] is None
        assert await attention(hq, operation) == []
        await target(hq, operation, {})  # `{}` removes it
        assert (await hq.http.get(f"/operations/{operation}")).json()["target"] is None
        assert operation not in dispatcher_state(hq.dispatcher).targets


async def hold_spare(hq) -> None:
    """SHIP-3 is kept from automation: the shortfall must be bought (the probe SHIP-2 never fits a trade)."""
    assert (await hq.http.post("/fleet/ships/hold", json={"ships": ["SHIP-3"]})).status_code == 200


async def test_a_ship_held_only_by_a_rule_is_not_taken_to_fill_a_target():
    async with running_hq(priced()) as hq:
        rule = {"match": {"ships": ["SHIP-3"]}, "do": {"hold": True}}
        assert (await hq.http.post("/automation/rules", json=rule)).status_code == 201
        operation = await pool(hq, ["SHIP-1"])
        await target(hq, operation, {"ships": 2})
        await turns(hq)
        assert members(hq, operation) == ["SHIP-1"]


async def test_without_a_fitting_ship_the_operation_says_so_and_attention_has_a_fix():
    async with running_hq(priced()) as hq:
        await hold_spare(hq)
        operation = await pool(hq, ["SHIP-1"])
        await target(hq, operation, {"ships": 3})
        await turns(hq)
        shown = (await hq.http.get(f"/operations/{operation}")).json()["target"]
        assert shown["shortfall"] == {"ship": 2} and shown["message"] == "below target: 1 of 3, no idle ship fits"
        [item] = await attention(hq, operation)
        assert item["code"] == "target_below"
        assert item["fix"][0]["path"] == f"/operations/{operation}" and item["fix"][0]["body"] == {"target": {}}


async def test_a_shortfall_nothing_idle_fits_is_bought_one_purchase_at_a_time():
    server = priced()
    async with running_hq(server) as hq:
        await hold_spare(hq)
        operation = await pool(hq, ["SHIP-1"])
        await target(hq, operation, {"ships": 3, "buy": BUY})
        await until(lambda: len(members(hq, operation)) == 3)
        assert sorted(members(hq, operation)[1:]) == bought(server)
        orders = [s for s in hq.supervisor.store.load() if s.kind == "buy_ships"]
        assert len(orders) == 1 and orders[0].order == {MINER: 2}  # one purchase for the whole shortfall
        await until(lambda: not dispatcher_state(hq.dispatcher).handovers and not hq.dispatcher.orders())
        await turns(hq)
        assert (await hq.http.get(f"/operations/{operation}")).json()["target"]["shortfall"] == {}
        assert len([s for s in hq.supervisor.store.load() if s.kind == "buy_ships"]) == 1  # no more


async def test_a_purchase_that_cannot_go_through_blocks_retries_and_shows_in_attention():
    server = priced(5_000)
    async with running_hq(server) as hq:
        await hold_spare(hq)
        operation = await pool(hq, ["SHIP-1"])
        started = hq.server.clock.now()
        await target(hq, operation, {"ships": 2, "buy": BUY})  # the ship costs more than the credits
        await until(lambda: dispatcher_state(hq.dispatcher).targets[operation].last_error)
        # Simulated time runs fast in the loop: left to run while we read, the clock could pass the retry time and
        # the dispatcher start the next purchase (shown as "buying") before the view is read. Freeze it for the reads.
        with patch.object(hq.server.clock, "advance", lambda seconds: None):
            shown = (await hq.http.get(f"/operations/{operation}")).json()["target"]
            assert "cannot buy" in shown["message"]
            [item] = await attention(hq, operation)
            assert item["code"] == "target_cannot_buy"
        for _ in range(3):
            await hq.http.post("/automation/rescan")
            await turns(hq)
        elapsed = (hq.server.clock.now() - started).total_seconds()  # simulated time runs fast in the loop
        assert len([s for s in hq.supervisor.store.load() if s.kind == "buy_ships"]) <= 1 + elapsed // 600
        assert bought(server) == []
