"""The HQ HTTP API over a real Dispatcher, Supervisor and cache, with the FakeServer and virtual time."""
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta

import httpx
import pytest
from test_cache import market, store_market
from test_dispatcher import STATION_B, A, B, C, settle, world

from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchAgentState
from client.scheduler import ApiScheduler
from harness.crash import make_api
from harness.fake_server import FakeServer
from hq.app import create_app
from hq.services import AgentTokenRejected, HQServices, import_actor_modules, live_services
from hq.settings import HQSettings
from models.agents.agent import Agent
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.control import SupervisorControl
from runtime.state import _STATE_TYPES
from runtime.store import StateStore
from runtime.supervisor import Supervisor


@dataclass
class HQ:
    http: httpx.AsyncClient
    server: FakeServer
    supervisor: Supervisor
    dispatcher: Dispatcher
    cache: SqlFetchCache

    async def settle(self) -> None:
        await settle(self.supervisor, self.dispatcher)


@asynccontextmanager
async def running_hq(server: FakeServer | None = None, policy: DispatcherPolicy | None = None,
                     settings: HQSettings | None = None, with_scheduler: bool = False):
    """The app with test services: its lifespan runs the dispatcher on the FakeServer; requests go in over ASGI."""
    server = server or world(ships=2)
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    holder: dict = {}

    @asynccontextmanager
    async def services():
        scheduler = ApiScheduler(clock=server.clock) if with_scheduler else None
        if scheduler is not None:
            scheduler.start()
        try:
            ctx = StepContext(make_api(server.transport(), scheduler), server.clock, cache=cache)
            async with Supervisor(ctx, store) as supervisor:
                dispatcher = Dispatcher(supervisor, policy or DispatcherPolicy(rescan_seconds=None))
                await dispatcher.start()
                holder.update(supervisor=supervisor, dispatcher=dispatcher)
                yield HQServices(dispatcher=dispatcher, cache=cache.reader, scheduler=scheduler, clock=server.clock)
        finally:
            if scheduler is not None:
                await scheduler.aclose()

    app = create_app(services=services, settings=settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
            hq = HQ(http, server, holder["supervisor"], holder["dispatcher"], cache)
            await hq.settle()
            yield hq


# --- status and dispatcher views -----------------------------------------------------------------------------------

async def test_health_counts_actors_and_reports_the_scheduler():
    async with running_hq(with_scheduler=True) as hq:
        body = (await hq.http.get("/health")).json()
        assert body["status"] == "ok" and body["dispatcher_actor_id"] == hq.dispatcher.actor_id
        assert body["actors"] == {"running": 1, "paused": 0, "by_kind": {"dispatcher": 1}}
        assert body["scheduler"]["sent"] >= 1 and body["scheduler"]["queued"] == 0
    async with running_hq() as hq:
        assert (await hq.http.get("/health")).json()["scheduler"] is None


async def test_ships_join_the_dispatcher_scan_with_the_cache():
    async with running_hq() as hq:
        ships = (await hq.http.get("/ships")).json()
        assert [s["symbol"] for s in ships] == ["SHIP-1", "SHIP-2"]
        first = ships[0]
        assert first["dispatcher"]["waypoint"] == A and first["dispatcher"]["held_by"] == []
        assert first["dispatcher"]["assignment"] is None and not first["dispatcher"]["reserved"]
        assert first["cached"]["nav"]["waypointSymbol"] == A
        assert first["cached_at"] == hq.server.clock.now().isoformat().replace("+00:00", "Z")


async def test_policy_jobs_and_rescan():
    async with running_hq() as hq:
        assert (await hq.http.get("/policy")).json()["rules"] == []
        jobs = (await hq.http.get("/jobs")).json()
        assert "station" in [j["name"] for j in jobs] and all(j["description"] for j in jobs)

        response = await hq.http.put("/policy", json={"rules": [STATION_B], "rescan_seconds": None})
        assert response.status_code == 200 and response.json()["ok"]
        await hq.settle()
        assert (await hq.http.get("/policy")).json()["rules"][0]["params"] == {"waypoint": B}
        assert {s.location for s in hq.server.ships.values()} == {B}

        unknown = await hq.http.put("/policy", json={"rules": [{"job": "no_such_job"}]})
        assert unknown.status_code == 422 and unknown.json()["error_kind"] == "invalid"
        assert "no_such_job" in unknown.json()["error"]
        assert (await hq.http.put("/policy", json={"rescan_seconds": -1})).status_code == 422  # FastAPI validation

        scans = hq.server.calls.count("GET /my/ships")
        response = await hq.http.post("/dispatcher/rescan")
        assert response.status_code == 202 and response.json() == {"ok": True}
        await hq.settle()
        assert hq.server.calls.count("GET /my/ships") == scans + 1


async def test_leases_show_the_holder_and_the_cached_ship():
    async with running_hq() as hq:
        start = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": C, "paused": True})
        actor_id = start.json()["actor_id"]
        [lease] = (await hq.http.get("/leases")).json()
        assert lease["resource"] == "ship:SHIP-1" and lease["ship"] == "SHIP-1"
        assert lease["actor_id"] == actor_id and lease["actor_kind"] == "travel" and lease["actor_paused"]
        assert lease["ship_data"]["symbol"] == "SHIP-1" and lease["ship_fetched_at"] is not None
        held_by = {s["symbol"]: s["dispatcher"]["held_by"] for s in (await hq.http.get("/ships")).json()}
        assert held_by == {"SHIP-1": [actor_id], "SHIP-2": []}


# --- actor commands ------------------------------------------------------------------------------------------------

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


# --- error kinds without a working dispatcher ------------------------------------------------------------------------

async def test_unstarted_dispatcher_is_503_and_unsupported_commands_are_501():
    server = world(ships=1)

    def app_with(make_control):
        @asynccontextmanager
        async def services():
            async with Supervisor(StepContext(make_api(server.transport()), server.clock),
                                  StateStore.in_memory()) as supervisor:
                yield HQServices(dispatcher=make_control(supervisor))
        return create_app(services=services)

    for make_control, status, kind in [(Dispatcher, 503, "unavailable"), (SupervisorControl, 501, "unsupported")]:
        app = app_with(make_control)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
                response = await http.put("/policy", json={"enabled": False})
                assert response.status_code == status and response.json()["error_kind"] == kind
                assert (await http.get("/agent")).status_code == 404  # no cache configured
                assert (await http.get("/markets/X")).status_code == 404


async def test_requests_outside_the_lifespan_are_503():
    app = create_app(services=lambda: None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
        assert (await http.get("/actors")).status_code == 503


# --- cache views -----------------------------------------------------------------------------------------------------

async def test_markets_and_prices_from_the_cache():
    async with running_hq() as hq:
        now = hq.server.clock.now()
        two_hours_ago = now - timedelta(hours=2)
        store_market(hq.cache, market("X1-TEST-A1", exports=["IRON"], prices={"IRON": (10, 8)}), two_hours_ago)
        store_market(hq.cache, market("X1-TEST-B2", imports=["IRON"], prices={"IRON": (30, 25)}), now)
        store_market(hq.cache, market("X1-TEST-C3", exchange=["IRON"]), now)  # never priced
        store_market(hq.cache, market("X1-OTHER-D4", imports=["IRON"], prices={"IRON": (40, 35)}), now,
                     system="X1-OTHER")

        markets = (await hq.http.get("/systems/X1-TEST/markets")).json()
        assert [m["symbol"] for m in markets] == ["X1-TEST-A1", "X1-TEST-B2", "X1-TEST-C3"]
        assert markets[2]["prices_at"] is None and markets[2]["market"]["tradeGoods"] is None
        assert (await hq.http.get("/systems/X1-NONE/markets")).json() == []

        one = (await hq.http.get("/markets/X1-TEST-B2")).json()
        assert one["market"]["tradeGoods"][0]["purchasePrice"] == 30 and one["prices_at"] is not None
        assert (await hq.http.get("/markets/X1-TEST-ZZ")).status_code == 404

        prices = (await hq.http.get("/goods/IRON/prices")).json()
        assert [p["market"] for p in prices["buy"]] == ["X1-TEST-A1", "X1-TEST-B2", "X1-OTHER-D4"]
        assert [p["market"] for p in prices["sell"]] == ["X1-OTHER-D4", "X1-TEST-B2", "X1-TEST-A1"]
        local = (await hq.http.get("/goods/IRON/prices", params={"system": "X1-TEST"})).json()
        assert [p["market"] for p in local["buy"]] == ["X1-TEST-A1", "X1-TEST-B2"]
        fresh = (await hq.http.get("/goods/IRON/prices", params={"system": "X1-TEST", "max_age_seconds": 3600}))
        assert [p["market"] for p in fresh.json()["buy"]] == ["X1-TEST-B2"]
        assert (await hq.http.get("/goods/IRON/prices", params={"max_age_seconds": 0})).status_code == 422
        assert (await hq.http.get("/goods/GOLD/prices")).json() == {"good": "GOLD", "buy": [], "sell": []}


async def test_agent_from_the_cache():
    async with running_hq() as hq:
        assert (await hq.http.get("/agent")).status_code == 404
        agent = Agent(symbol="TESTER", headquarters=A, credits=123, startingFaction="COSMIC", shipCount=2)
        hq.cache.store(FetchAgentState(result=agent, fetched_at=hq.server.clock.now()))
        body = (await hq.http.get("/agent")).json()
        assert body["agent"]["credits"] == 123 and body["fetched_at"] is not None


# --- app setup -----------------------------------------------------------------------------------------------------

async def test_cors_is_off_by_default_and_configurable():
    preflight = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"}
    async with running_hq() as hq:
        response = await hq.http.options("/actors", headers=preflight)
        assert "access-control-allow-origin" not in response.headers
    async with running_hq(settings=HQSettings(cors_origins=["http://localhost:5173"])) as hq:
        response = await hq.http.options("/actors", headers=preflight)
        assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
        response = await hq.http.get("/health", headers={"Origin": "http://localhost:5173"})
        assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_openapi_documents_every_endpoint():
    paths = create_app(services=lambda: None).openapi()["paths"]
    assert {"/health", "/actors", "/actors/{actor_id}", "/actors/{actor_id}/pause", "/actors/{actor_id}/resume",
            "/actors/{actor_id}/cancel", "/commands", "/policy", "/jobs", "/dispatcher/rescan", "/ships", "/leases",
            "/agent", "/systems/{system}/markets", "/markets/{waypoint}", "/goods/{good}/prices"} <= set(paths)
    assert {"get", "put"} <= set(paths["/policy"])
    assert "409" in paths["/actors/{actor_id}/pause"]["post"]["responses"]


def test_settings_from_env(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nSPACETRADERS_AGENT_TOKEN=from-file\n")
    settings = HQSettings.from_env({"HQ_ENV_FILE": str(env_file), "HQ_PORT": "9001", "HQ_DB": "x.db",
                                    "HQ_CORS_ORIGINS": "http://a, http://b", "HQ_INITIAL_POLICY": '{"enabled": false}'})
    assert (settings.host, settings.port, settings.db_path) == ("127.0.0.1", 9001, "x.db")
    assert settings.cors_origins == ["http://a", "http://b"] and settings.initial_policy == {"enabled": False}
    assert settings.agent_token == "from-file" and "from-file" not in repr(settings)
    from_env = HQSettings.from_env({"HQ_ENV_FILE": str(env_file), "SPACETRADERS_AGENT_TOKEN": "env"})
    assert from_env.agent_token == "env"
    assert HQSettings.from_env({"HQ_ENV_FILE": str(tmp_path / "missing")}).agent_token is None


async def test_live_services_need_a_token():
    with pytest.raises(AgentTokenRejected):
        async with live_services(HQSettings()):
            pass


def test_every_actor_module_is_registered():
    import_actor_modules()
    assert {"dispatcher", "travel", "navigate", "fetch_ships", "fetch_agent"} <= set(_STATE_TYPES)

