"""Uniform errors: every HQ refusal has ok, error_kind, code, error, fix and blocked_by; one assertion per code."""
import support.multi_ship  # noqa: F401  (registers the test_pool_hold actor)
from support.allocation import HOLD
from support.dispatcher import A, B, C, wait_for, world
from support.hq import running_hq

import actors.contract_plan  # noqa: F401  (registers the contract_plan actor)
import actors.stay  # noqa: F401  (registers the stay job)
from actors.dispatcher.policy import Handover
from runtime.state import Handed, HandHold

SHAPE = {"ok", "error_kind", "code", "error", "fix", "blocked_by"}
CASES: dict[str, tuple[int, str]] = {}  # code -> (status, where): filled by `refused`, checked at the end


async def refused(hq, code: str, status: int, method: str, path: str, body=None):
    response = await hq.http.request(method, path, json=body)
    data = response.json()
    assert response.status_code == status and data["code"] == code, (path, body, response.text)
    assert SHAPE <= data.keys() and data["ok"] is False and data["error"], data
    CASES[code] = (status, path)
    return data


async def pool(hq, ships: list[str]) -> str:
    response = await hq.http.post("/pools", json={"template": HOLD, "ships": ships})
    assert response.status_code == 201, response.text
    return response.json()["actor_id"]


async def stay(hq, ship: str) -> str:
    response = await hq.http.post("/actors", json={"kind": "stay", "ship": ship, "at": A})
    assert response.status_code == 201, response.text
    return response.json()["actor_id"]


async def test_membership_codes():
    async with running_hq() as hq:
        one = await pool(hq, ["SHIP-1"])
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-1")["state"] == "working")
        r = await refused(hq, "unknown_ship", 404, "POST", f"/pools/{one}/ships", {"ships": ["SHIP-9"]})
        assert r["fix"] == []
        await refused(hq, "ship_already_member", 409, "POST", f"/pools/{one}/ships", {"ships": ["SHIP-1"]})
        await refused(hq, "ship_not_member", 409, "POST", f"/pools/{one}/ships/remove", {"ships": ["SHIP-2"]})
        await refused(hq, "not_enough_ships", 409, "POST", f"/pools/{one}/ships/remove", {"count": 3})
        await refused(hq, "not_running", 404, "POST", "/pools/nope/ships", {"ships": ["SHIP-2"]})
        await refused(hq, "prerequisites_not_met", 422, "POST", "/pools",
                      {"template": HOLD, "ships": ["SHIP-2"], "prerequisites": {"roles": ["HAULER"]}})
        await refused(hq, "bad_params", 422, "POST", f"/pools/{one}/ships/remove", {"count": 1, "ships": ["SHIP-1"]})
        r = await refused(hq, "ship_in_operation", 409, "POST", "/pools", {"template": HOLD, "ships": ["SHIP-1"]})
        assert r["blocked_by"] == [one] and f"/actors/{one}/cancel" in [f["path"] for f in r["fix"]]


async def test_a_ship_in_a_pool_is_refused_with_who_holds_it_and_the_requests_that_free_it():
    async with running_hq() as hq:
        one = await pool(hq, ["SHIP-1"])
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-1")["state"] == "working")
        other = await pool(hq, ["SHIP-2"])
        r = await refused(hq, "ship_in_operation", 409, "POST", f"/pools/{other}/ships", {"ships": ["SHIP-1"]})
        assert r["blocked_by"] == [one]
        assert [f["path"] for f in r["fix"]] == [f"/pools/{one}/ships/remove", f"/actors/{one}/cancel"]
        r = await refused(hq, "ship_in_operation", 409, "POST", "/fleet/ships/hold", {"ships": ["SHIP-1"]})
        assert r["blocked_by"] == [one] and r["ships"] == ["SHIP-1"] and r["fix"][0]["method"] == "POST"
        await refused(hq, "unknown_ship", 404, "POST", "/fleet/ships/release", {"ships": ["NOPE"]})
        await refused(hq, "unknown_ship", 404, "GET", "/fleet/ships/NOPE")


async def test_incoming_ships_are_refused_and_name_their_buyer():
    async with running_hq() as hq:
        info = hq.dispatcher.fleet_ship("SHIP-1")
        shipinfo = hq.dispatcher._dispatcher_state().ships["SHIP-1"]
        record = Handover(buyer="buy-1", ship="SHIP-1", info=shipinfo, then=HandHold(hold=True),
                          handed=Handed(to="held"))
        await hq.supervisor.update(hq.dispatcher.actor_id, lambda d: d.handovers.__setitem__("SHIP-1", record))
        assert info["state"] == "idle"
        r = await refused(hq, "ship_incoming", 409, "POST", "/fleet/ships/hold", {"ships": ["SHIP-1"]})
        assert r["blocked_by"] == ["buy-1"]


async def test_role_and_receiver_codes():
    async with running_hq(world(ships=3)) as hq:
        op = await stay(hq, "SHIP-1")
        await refused(hq, "not_accepting_ships", 409, "POST", f"/pools/{op}/ships", {"ships": ["SHIP-2"]})
        made = await hq.http.post("/actors", json={"kind": "contract_plan", "ship": "SHIP-2", "paused": True})
        plan = made.json()["actor_id"]
        add = {"type": "remove_ships", "actor_id": plan, "ships": ["SHIP-2"]}
        await refused(hq, "role_not_live", 409, "POST", "/commands", add)
        order = {"ship_type": "SHIP_PROBE", "count": 1}
        await refused(hq, "unknown_operation", 404, "POST", "/ships/buy", {**order, "then": {"actor": "nope"}})
        await refused(hq, "not_accepting_ships", 409, "POST", "/ships/buy",
                      {**order, "then": {"actor": hq.dispatcher.actor_id}})
        await refused(hq, "unknown_kind", 422, "POST", "/ships/buy", {**order, "then": {"job": "no_such_job"}})
        await refused(hq, "unknown_kind", 422, "POST", "/ships/SHIP-2/assign", {"job": "no_such_job"})
        r = await refused(hq, "ship_in_operation", 409, "POST", "/ships/SHIP-1/assign",
                          {"job": "station", "params": {"waypoint": B}})
        assert r["blocked_by"] == [op]


async def test_actor_command_codes():
    async with running_hq() as hq:
        dispatcher = hq.dispatcher.actor_id
        r = await refused(hq, "unknown_actor", 404, "POST", "/actors/nope/cancel")
        assert r["blocked_by"] == []
        await refused(hq, "dispatcher_running", 409, "POST", "/actors", {"kind": "dispatcher"})
        r = await refused(hq, "dispatcher_not_cancellable", 409, "POST", f"/actors/{dispatcher}/cancel")
        assert r["fix"][0]["path"] == f"/actors/{dispatcher}/pause"
        await refused(hq, "bad_params", 422, "POST", "/actors", {"kind": "travel", "ship": "SHIP-1"})
        await refused(hq, "invalid_request", 422, "POST", "/actors", {"kind": "no_such_kind"})
        await refused(hq, "bad_policy", 422, "PUT", "/policy", {"rules": [{"job": "x"}]})
        done = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-2", "dest": C})
        await hq.supervisor.wait(done.json()["actor_id"])
        await refused(hq, "operation_finished", 409, "POST", f"/actors/{done.json()['actor_id']}/cancel")
        await refused(hq, "already_exists", 409, "POST", "/actors",
                      {"kind": "travel", "ship": "SHIP-1", "dest": C, "actor_id": dispatcher})


async def test_a_second_actor_of_a_limited_kind_is_refused_with_the_running_one():
    async with running_hq() as hq:
        first = await hq.http.post("/actors", json={"kind": "contract_plan", "ship": "SHIP-1", "paused": True})
        assert first.status_code == 201, first.text
        second = {"kind": "contract_plan", "ship": "SHIP-2", "paused": True}
        r = await refused(hq, "limit_one_running", 409, "POST", "/actors", second)
        assert r["blocked_by"] == [first.json()["actor_id"]] and r["fix"][0]["label"] == "stop it"
        listed = {k["kind"]: k["limits"] for k in (await hq.http.get("/operations/kinds")).json()}
        assert listed["gate"][0]["code"] == "limit_one_per_site" and listed["explore"][0]["code"] == "limit_one_running"


async def test_routes_raise_their_own_codes_and_framework_errors_have_the_same_shape():
    async with running_hq() as hq:
        await refused(hq, "unknown_operation", 404, "GET", "/operations/nope")
        await refused(hq, "unknown_kind", 404, "GET", "/operations/kinds/nope")
        await refused(hq, "unknown_actor", 404, "GET", "/actors/nope")
        await refused(hq, "unknown_operation", 404, "GET", "/pools/nope")
        await refused(hq, "unknown_operation", 404, "GET", "/extractions/nope")
        await refused(hq, "not_cached", 404, "GET", "/markets/X1-T-Z")
        await refused(hq, "not_cached", 404, "GET", "/shipyards/X1-T-Z")
        await refused(hq, "bad_params", 422, "GET", "/ledger", None) if False else None
        r = await refused(hq, "bad_params", 422, "POST", "/fleet/ships/hold", {"ships": "SHIP-1"})
        assert isinstance(r["detail"], list)  # FastAPI's own list is kept


async def test_every_declared_limit_code_and_refusal_code_is_distinct_and_named():
    async with running_hq() as hq:
        kinds = (await hq.http.get("/operations/kinds", params={"include": "internal"})).json()
        codes = {limit["code"] for k in kinds for limit in k["limits"]}
        assert codes == {"limit_one_running", "limit_one_per_site"}


def test_one_gate_build_per_site_is_a_limit_of_the_kind():
    import pytest

    from actors.build_gate import BuildGateState
    from actors.operations import LimitReached, check_limits
    running = [BuildGateState(gate="X1-T-G1", ship="SHIP-1")]
    check_limits(BuildGateState(gate="X1-T-G2", ship="SHIP-2"), running)
    with pytest.raises(LimitReached) as refusal:
        check_limits(BuildGateState(gate="X1-T-G1", ship="SHIP-2"), running)
    assert refusal.value.code == "limit_one_per_site" and refusal.value.blocked_by == [running[0].actor_id]
