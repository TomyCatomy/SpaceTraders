"""The web UI's demo (scripts/ui_demo) starts and serves a busy fleet."""
import httpx

from hq.app import create_app
from hq.settings import HQSettings
from scripts.ui_demo import demo_services


async def test_the_demo_serves_a_busy_fleet():
    app = create_app(services=demo_services, settings=HQSettings())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hq") as http:
            overview = (await http.get("/overview")).json()
    assert sum(overview["ships_by_state"].values()) == 27
    assert overview["ships_by_state"]["working"] >= 20
    assert {"trade", "extraction", "contract", "gate", "scout"} <= {o["kind"] for o in overview["operations"]}
