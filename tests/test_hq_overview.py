"""GET /overview: credits, net per hour, ships by state, operations and the attention list with its fixes."""
from datetime import UTC, datetime, timedelta

from support.dispatcher import A, B, policy, wait_for
from support.hq import running_hq
from support.stalled import LoopState, until_parked

import actors.stay  # noqa: F401  (registers the stay job)
from hq.attention import attention


async def overview(hq) -> dict:
    response = await hq.http.get("/overview")
    assert response.status_code == 200, response.text
    return response.json()


def seed_ledger(hq, actor_id: str, minutes_ago: int, amount: int) -> None:
    at = hq.server.clock.now() - timedelta(minutes=minutes_ago)
    hq.cache.note_ledger([{"key": f"{actor_id}-{minutes_ago}", "at": at, "actor_kind": "trade", "actor_id": actor_id,
                           "kind": "SELL", "ship": "SHIP-1", "good": "IRON", "units": 1, "amount": amount,
                           "waypoint": None}], at)


async def test_an_idle_fleet_shows_its_ships_by_state_and_no_attention():
    async with running_hq() as hq:
        body = await overview(hq)
        assert body["ships_by_state"] == {"idle": 2, "working": 0, "incoming": 0, "held": 0}
        assert body["operations"] == [] and body["operations_by_status"] == {} and body["attention"] == []
        assert body["net_per_hour"] == {"last_hour": 0.0, "last_24h": 0.0} and body["credits"] is None
        assert body["stalled"] == {"minutes": 20, "actors": 0, "ships": 0, "parked": 0} and body["api_load"] is None


async def test_running_operations_and_their_net_come_from_the_ledger():
    async with running_hq() as hq:
        for ship in ("SHIP-1", "SHIP-2"):
            await hq.http.post("/actors", json={"kind": "stay", "ship": ship, "at": A})
        await wait_for(lambda: len(hq.dispatcher.operations()) == 2)
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-2")["state"] == "working")
        [first, _] = [s["operation_id"] for s in (await hq.http.get("/fleet/ships")).json()]
        seed_ledger(hq, first, 10, 600)
        seed_ledger(hq, first, 120, 2400)  # outside the hour, inside the day
        body = await overview(hq)
        assert body["ships_by_state"]["working"] == 2 and len(body["operations"]) == 2
        by_id = {o["id"]: o for o in body["operations"]}
        assert by_id[first]["net_last_hour"] == 600 and by_id[first]["kind"] == "station" and by_id[first]["ships"] == 1
        assert body["net_per_hour"] == {"last_hour": 600.0, "last_24h": 125.0}
        assert sum(body["operations_by_status"].values()) == 2


async def test_idle_ships_for_a_while_ask_to_be_held_and_the_fix_works():
    async with running_hq() as hq:
        hq.server.clock.advance(25 * 60)
        items = (await overview(hq))["attention"]
        assert {(i["code"], i["subject"]["id"]) for i in items} == {("idle_ship", "SHIP-1"), ("idle_ship", "SHIP-2")}
        [fix] = next(i for i in items if i["subject"]["id"] == "SHIP-1")["fix"]
        assert (fix["method"], fix["path"]) == ("POST", "/fleet/ships/hold")
        assert (await hq.http.post(fix["path"], json=fix["body"])).status_code == 200
        assert [i["subject"]["id"] for i in (await overview(hq))["attention"]] == ["SHIP-2"]  # held on purpose now


async def test_automation_off_with_idle_ships_is_one_item_with_the_request_that_turns_it_on():
    async with running_hq(policy=policy(enabled=False)) as hq:
        hq.server.clock.advance(25 * 60)
        [item] = (await overview(hq))["attention"]
        assert item["code"] == "automation_off" and "SHIP-1" in item["message"]
        [fix] = item["fix"]
        assert (fix["method"], fix["path"], fix["body"]["enabled"]) == ("PATCH", "/automation", True)
        assert (await hq.http.request(fix["method"], fix["path"], json=fix["body"])).status_code == 200
        assert (await hq.http.get("/automation")).json()["enabled"] is True


async def test_a_stalled_operation_is_listed_with_the_request_that_stops_it():
    async with running_hq() as hq:
        loop = LoopState(ship="SHIP-1")
        assert (await hq.http.post("/actors", json=loop.model_dump(mode="json"))).status_code == 201
        await until_parked(hq.supervisor, [loop.actor_id])
        hq.server.clock.advance(60)
        body = await overview(hq)
        [item] = [i for i in body["attention"] if i["code"] == "stalled_operation"]
        assert item["subject"] == {"kind": "operation", "id": loop.actor_id} and body["stalled"]["actors"] == 1
        [fix] = item["fix"]
        assert (await hq.http.request(fix["method"], fix["path"])).status_code == 200
        assert not [i for i in (await overview(hq))["attention"] if i["code"] == "stalled_operation"]


async def test_a_ship_kept_somewhere_on_purpose_is_never_listed_however_long_it_waits():
    async with running_hq() as hq:
        stay = {"kind": "stay", "ship": "SHIP-1", "at": B}
        op = (await hq.http.post("/actors", json=stay)).json()["actor_id"]
        await wait_for(lambda: hq.dispatcher.operation(op)["status"] == "waiting")
        hq.server.clock.advance(31 * 60)
        assert hq.dispatcher.operation(op)["waiting_on"]["parked"] is True
        assert not [i for i in (await overview(hq))["attention"] if i["subject"]["id"] == op]


def test_a_long_wait_that_is_not_by_design_is_listed_with_the_request_that_stops_it():
    now = datetime(2026, 1, 3, tzinfo=UTC)
    since = (now - timedelta(minutes=31)).isoformat()

    def waiting(op_id: str, parked: bool) -> dict:
        return {"id": op_id, "title": "Trade (S1)", "status": "waiting", "target": None,
                "waiting_on": {"reason": "no route", "since": since, "parked": parked}}
    [item] = attention({"actors": [], "ships": []}, [waiting("a", False), waiting("b", True)], {}, now)
    assert item["code"] == "operation_waiting" and item["subject"]["id"] == "a"
    assert item["fix"][0]["path"] == "/operations/a" and item["fix"][0]["method"] == "DELETE"


def test_a_recent_failure_is_listed_with_a_request_to_see_why_and_old_ones_are_not():
    now = datetime(2026, 1, 3, tzinfo=UTC)

    def failed(op_id: str, ago: timedelta) -> dict:
        return {"id": op_id, "title": "Trade (S1)", "status": "failed", "waiting_on": None,
                "finished_at": (now - ago).isoformat(), "outcome": {"status": "failed", "reason": "no fuel"}}
    stalled = {"actors": [], "ships": []}
    items = attention(stalled, [failed("new", timedelta(hours=2)), failed("old", timedelta(days=2))], {}, now)
    [item] = items
    assert item["code"] == "operation_failed" and item["subject"]["id"] == "new" and "no fuel" in item["message"]
    assert item["fix"] == [{"label": "see why", "method": "GET", "path": "/operations/new", "body": None}]
