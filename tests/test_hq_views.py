"""HQ: status, dispatcher and cache views; settings and wiring."""
from datetime import timedelta

import pytest
from support.cache import market, store_market
from support.dispatcher import STATION_B, A, B, C
from support.hq import running_hq

from actors.fetch import FetchAgentState
from hq.app import create_app
from hq.services import AgentTokenRejected, import_actor_modules, live_services
from hq.settings import HQSettings
from models.agents.agent import Agent
from runtime.state.base import _STATE_TYPES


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
        assert (await hq.http.get("/policy")).json()["rules"][0]["do"]["start"]["params"] == {"waypoint": B}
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
            "/agent", "/systems/{system}/markets", "/markets/{waypoint}", "/goods/{good}/prices",
            "/events", "/systems/{system}/shipyards", "/shipyards/{waypoint}", "/ship-types/{ship_type}/prices",
            "/earnings", "/ledger", "/pools"} <= set(paths)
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
    assert (settings.events_heartbeat_seconds, settings.events_queue_size) == (15.0, 1000)
    events = HQSettings.from_env({"HQ_EVENTS_HEARTBEAT": "2.5", "HQ_EVENTS_QUEUE": "10", "HQ_ENV_FILE": "-"})
    assert (events.events_heartbeat_seconds, events.events_queue_size) == (2.5, 10)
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
