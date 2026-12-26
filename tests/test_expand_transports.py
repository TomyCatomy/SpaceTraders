"""Expand sizes the running extraction's transports: by measured value once there is one, by the extraction's sizing
before; a held ship is never taken and none is bought."""
import httpx
from support.dispatcher import wait_for
from support.expand import TOKEN
from support.extraction import A1, GAS, SIPHON, seed, world
from support.hq import running_hq, start_operation

from scripts.common.runtime import HqRuntime
from scripts.expand import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import observe
from scripts.expand.markets.look import look_markets
from scripts.expand.markets.transports import look_extraction, transports
from scripts.expand.progress import ExpandProgress, SystemMarket

CREW = {"extractor": [{"ship": "D1", "site": GAS, "mode": "SIPHON"}, {"ship": "D2", "site": GAS, "mode": "SIPHON"}]}


async def test_an_idle_unheld_hauler_joins_the_running_extraction():
    server = world()
    server.headquarters = A1
    server.add_ship("D2", GAS, status="IN_ORBIT", mounts=[SIPHON], cargo_capacity=8, fuel=100, fuel_capacity=100,
                    speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    async with running_hq(server=server, with_budget=True) as hq:
        seed(hq.cache, hq.server)
        assert (await hq.http.post("/actors", json={"kind": "fetch_agent"})).is_success
        op = await start_operation(hq, "extraction", CREW, {"sites": [{"mode": "SIPHON", "waypoint": GAS}]})
        await wait_for(lambda: hq.supervisor.get(op).sizing.get("needed_ships", 0) > 0, limit=100_000)
        held = await hq.http.post("/fleet/ships/hold", json={"ships": ["ST1", "SV"]})
        assert held.status_code == 200, held.text
        await wait_for(lambda: hq.cache.reader.agent() is not None, limit=100_000)
        client = ExpandHq("http://hq", httpx.ASGITransport(app=hq.app))
        try:
            cfg, progress = ExpandConfig(), ExpandProgress(agent=TOKEN)
            look = await observe(HqRuntime(client, server.clock, "TESTER"), cfg)
            extraction = await look_extraction(client, look, cfg)
            markets = await look_markets(client, look, progress, cfg, extraction.worth())
            progress.markets = {system: SystemMarket(size=0) for system in markets.systems}
            [action] = transports(extraction, markets, progress, cfg)
            assert action.command.role == "transport" and action.command.ships[0] not in ("ST1", "SV")
            assert action.command.ships[0] not in markets.systems[look.system].spare
            result = await client.execute(action.command)
            assert result.ok, result.error
        finally:
            await client.close()
        await wait_for(lambda: action.command.ships[0] in hq.supervisor.get(op).transports, limit=100_000)
        assert "ST1" not in hq.supervisor.get(op).transports
