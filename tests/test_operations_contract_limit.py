"""The `contract` kind's limit (one at a time) through `POST /operations`: a running, paused or still-pending one."""
from datetime import UTC, datetime

import pytest
from support.buy_and_hand import dispatcher_state
from support.buy_ships import A1, MINER, Y1, world
from support.hq import running_hq
from support.trade import seed

from actors.contract_plan import ContractPlanState  # also registers the contract job
from actors.operations import LimitReached, PendingStart, check_kind_limits

SHAPE = {"ok", "error_kind", "code", "error", "fix", "blocked_by"}
COMMAND = {"kind": "contract", "ships": {"command": ["SHIP-1"]}}


def contract_world():
    """The buy_ships world with an open contract for far more COPPER than the market holds or the credits buy, so the
    plan is still buying (not done, not failed) when the test looks. A contract the FakeServer can fill ends within a
    few steps, and an unsellable good or a hard price limit fails the plan at once."""
    server = world()
    server.add_ship("SHIP-3", A1)
    server.add_good(A1, "COPPER", "EXPORT", price=50, volume=10)
    server.contract("C1", ("COPPER", A1, 1_000_000), accepted=False)
    return server


async def post(hq, body: dict, status: int):
    response = await hq.http.post("/operations", json=body)
    assert response.status_code == status, response.text
    return response.json()


async def refused(hq, body: dict, blocker: str) -> dict:
    data = await post(hq, body, 409)
    assert data["code"] == "limit_one_running" and data["ok"] is False and SHAPE <= data.keys(), data
    assert data["blocked_by"] == [blocker] and data["error_kind"] == "conflict", data
    assert [(f["method"], f["path"]) for f in data["fix"]] == [("DELETE", f"/operations/{blocker}")], data
    return data


async def test_a_second_contract_is_refused_until_the_first_is_stopped():
    async with running_hq(contract_world()) as hq:
        first = (await post(hq, COMMAND, 201))["id"]
        assert (await hq.http.post(f"/operations/{first}/pause")).status_code == 200  # held open
        assert (await hq.http.get(f"/operations/{first}")).json()["status"] == "paused"
        second = {**COMMAND, "ships": {"command": ["SHIP-3"]}}
        await refused(hq, second, first)
        assert [o["id"] for o in (await hq.http.get("/operations")).json() if o["kind"] == "contract"] == [first]
        stopped = await hq.http.delete(f"/operations/{first}", params={"release": "true"})
        assert stopped.status_code == 200, stopped.text
        again = await post(hq, second, 201)
        assert again["kind"] == "contract" and again["id"] != first


async def test_a_pending_contract_start_blocks_a_second_one():
    server = contract_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        buy = {"kind": "contract", "ships": {"command": [{"buy": {"type": MINER, "shipyard": Y1}}]}}
        pending = (await post(hq, buy, 201))["id"]
        assert hq.supervisor.get(pending) is None and pending in dispatcher_state(hq.dispatcher).starts
        data = await refused(hq, COMMAND, pending)
        assert "already running" in data["error"]
        assert [o["id"] for o in (await hq.http.get("/operations")).json() if o["kind"] == "contract"] == [pending]


def test_a_pending_start_whose_actor_exists_already_blocks_once():
    """Its first ship just built the actor, the pending record is not yet dropped: one blocker, one `fix`."""
    actor = ContractPlanState(actor_id="op", ship="SHIP-1")
    pending = {"op": PendingStart(kind="contract", run_mode="single", started_at=datetime(2026, 1, 1, tzinfo=UTC))}
    with pytest.raises(LimitReached) as refusal:
        check_kind_limits("contract", lambda _: None, [actor], pending)
    assert refusal.value.blocked_by == ["op"] and len(refusal.value.fix) == 1
