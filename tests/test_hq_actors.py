"""HQ: starting and controlling actors, commands, and errors."""
from contextlib import asynccontextmanager

import httpx
import pytest
from support.dispatcher import A, B, C, world
from support.hq import running_hq

from actors.dispatcher import Dispatcher
from harness.crash import make_api
from hq.app import create_app
from hq.services import HQServices
from runtime.actor import StepContext
from runtime.control import SupervisorControl
from runtime.store import StateStore
from runtime.supervisor import Supervisor


async def test_start_pause_resume_and_finished_history():
    """The actor starts paused (an unpaused trip would end within one HTTP request in virtual time); pause is
    idempotent. Pausing a running actor is covered by the dispatcher command test below and tests/test_control.py."""
    async with running_hq() as hq:
        response = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": C, "paused": True})
        assert response.status_code == 201
        result = response.json()
        actor_id = result["actor_id"]
        assert result["ok"] and result["actor_ids"] == [actor_id] and result["state"]["dest"] == C

        paused = await hq.http.post(f"/actors/{actor_id}/pause")
        assert paused.status_code == 200 and paused.json()["state"]["paused"]
        view = (await hq.http.get(f"/actors/{actor_id}")).json()
        assert view["kind"] == "travel" and view["status"] == "RUNNING" and view["paused"]
        assert view["state"]["ship"] == "SHIP-1"
        assert [a["actor_id"] for a in (await hq.http.get("/actors", params={"paused": True})).json()] == [actor_id]
        assert [a["kind"] for a in (await hq.http.get("/actors", params={"paused": False})).json()] == ["dispatcher"]
        assert len((await hq.http.get("/actors", params={"kind": "travel"})).json()) == 1
        health = (await hq.http.get("/health")).json()["actors"]
        assert health == {"running": 2, "paused": 1, "by_kind": {"dispatcher": 1, "travel": 1}}

        # The ship is leased by the paused actor: another actor may not take it.
        taken = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": A})
        assert taken.status_code == 409 and taken.json()["error_kind"] == "conflict"
        assert "LeaseConflict" in taken.json()["error"]

        resumed = await hq.http.post(f"/actors/{actor_id}/resume")
        assert resumed.status_code == 200 and not resumed.json()["state"]["paused"]
        await hq.supervisor.wait(actor_id)
        assert (await hq.http.get(f"/actors/{actor_id}")).json()["status"] == "DONE"  # finished: from the store
        assert [a["kind"] for a in (await hq.http.get("/actors")).json()] == ["dispatcher"]
        assert hq.server.ships["SHIP-1"].location == C

        for action in ("pause", "resume", "cancel"):
            finished = await hq.http.post(f"/actors/{actor_id}/{action}")
            assert finished.status_code == 409 and "already finished" in finished.json()["error"]


async def test_cancel_releases_the_ship_and_keeps_history():
    async with running_hq() as hq:
        start = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-2", "dest": C, "paused": True})
        actor_id = start.json()["actor_id"]
        cancelled = await hq.http.post(f"/actors/{actor_id}/cancel")
        assert cancelled.status_code == 200 and cancelled.json()["state"]["status"] == "CANCELLED"
        assert (await hq.http.get(f"/actors/{actor_id}")).json()["status"] == "CANCELLED"
        assert (await hq.http.get("/leases")).json() == []


async def test_unknown_actors_are_404():
    async with running_hq() as hq:
        assert (await hq.http.get("/actors/nope")).status_code == 404
        for action in ("pause", "resume", "cancel"):
            response = await hq.http.post(f"/actors/nope/{action}")
            assert response.status_code == 404 and response.json()["error_kind"] == "not_found"


@pytest.mark.parametrize("state, status, needle", [
    ({"kind": "no_such_kind"}, 422, "unknown state kind"),
    ({"kind": "travel", "ship": "SHIP-1"}, 422, "ValidationError"),  # no dest
    ({"kind": "travel", "ship": "SHIP-1", "dest": C, "status": "DONE"}, 422, "must be RUNNING"),
    ({"kind": "dispatcher"}, 409, "already running"),
])
async def test_invalid_or_conflicting_starts(state, status, needle):
    async with running_hq() as hq:
        response = await hq.http.post("/actors", json=state)
        assert response.status_code == status and needle in response.json()["error"]
        assert not response.json()["ok"]


async def test_starting_an_existing_actor_id_is_a_conflict():
    async with running_hq() as hq:
        response = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": C,
                                                       "actor_id": hq.dispatcher.actor_id})
        assert response.status_code == 409 and "already exists" in response.json()["error"]
        assert (await hq.http.post("/actors", json=["not", "an", "object"])).status_code == 422


async def test_generic_commands_pass_through():
    async with running_hq() as hq:
        dispatcher_id = hq.dispatcher.actor_id
        paused = await hq.http.post("/commands", json={"type": "pause", "actor_id": dispatcher_id})
        assert paused.status_code == 200 and paused.json()["actor_ids"] == [dispatcher_id]
        assert (await hq.http.post("/commands", json={"type": "resume", "actor_id": dispatcher_id})).json()["ok"]
        refused = await hq.http.post("/commands", json={"type": "cancel", "actor_id": dispatcher_id})
        assert refused.status_code == 409 and "cannot be cancelled" in refused.json()["error"]
        bad_policy = await hq.http.post("/commands", json={"type": "set_policy", "policy": {"rules": [{"job": "x"}]}})
        assert bad_policy.status_code == 422 and bad_policy.json()["error_kind"] == "invalid"
        assert (await hq.http.post("/commands", json={"type": "explode"})).status_code == 422
        started = await hq.http.post("/commands", json={"type": "start", "state": {"kind": "travel", "ship": "SHIP-1",
                                                                                   "dest": B}})
        assert started.status_code == 200 and started.json()["ok"]
        await hq.supervisor.wait(started.json()["actor_id"])


async def test_unstarted_dispatcher_is_503_and_unsupported_commands_are_501():
    server = world(ships=1)

    def app_with(make_control):
        @asynccontextmanager
        async def services():
            async with Supervisor(StepContext(make_api(server.transport()), server.clock),
                                  StateStore.in_memory()) as supervisor:
                yield HQServices(dispatcher=make_control(supervisor))
        return create_app(services=services)

    for make_control, status, kind, code in [(Dispatcher, 503, "unavailable", "dispatcher_not_started"),
                                             (SupervisorControl, 501, "unsupported", "unsupported")]:
        app = app_with(make_control)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
                response = await http.put("/policy", json={"enabled": False})
                assert response.status_code == status and response.json()["error_kind"] == kind
                assert response.json()["code"] == code
                no_cache = await http.get("/agent")  # no cache configured
                assert no_cache.status_code == 404 and no_cache.json()["code"] == "no_cache"
                assert (await http.get("/markets/X")).status_code == 404


async def test_requests_outside_the_lifespan_are_503():
    app = create_app(services=lambda: None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
        down = await http.get("/actors")
        assert down.status_code == 503 and down.json()["code"] == "hq_not_running"
