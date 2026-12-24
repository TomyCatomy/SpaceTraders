"""After the gate expand ends the home extraction, frees its transports and scraps the drones and surveyor only."""
import httpx
from support.dispatcher import wait_for
from support.expand import TOKEN
from support.extraction import A1, AST, seed, world
from support.hq import running_hq, start_operation

from scripts.common.runtime import HqRuntime
from scripts.expand import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import observe
from scripts.expand.progress import ExpandProgress
from scripts.expand.scrap import scrap_extractors

CREW = {"extractor": [{"ship": "M1", "site": AST, "mode": "MINE"}], "transport": ["T1"]}
EXTRACTORS = {"M1", "D1", "SV"}


def scrap_world():
    server = world()
    server.headquarters = A1
    server.add_shipyard(A1, "SHIP_MINING_DRONE")
    server.add_ship("C1", A1, role="COMMAND", mounts=["MOUNT_MINING_LASER_II"])
    server.add_ship("P1", A1, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0, cargo_capacity=0)
    return server


async def tick(hq, client, progress, cfg) -> list:
    look = await observe(HqRuntime(client, hq.server.clock, "TESTER"), cfg)
    look.gate_complete = True
    actions = await scrap_extractors(client, look, progress, cfg)
    for action in actions:
        if action.command is not None:
            progress.attempts[action.key] = look.now
            result = await client.execute(action.command)
            assert result.ok, result.error
    return actions


async def test_the_extraction_ends_and_only_drones_and_surveyors_are_sold():
    async with running_hq(server=scrap_world(), with_budget=True) as hq:
        seed(hq.cache, hq.server)
        assert (await hq.http.post("/actors", json={"kind": "fetch_agent"})).is_success
        op = await start_operation(hq, "extraction", CREW, {"sites": [{"mode": "MINE", "waypoint": AST}]})
        client = ExpandHq("http://hq", httpx.ASGITransport(app=hq.app))
        progress, cfg = ExpandProgress(agent=TOKEN), ExpandConfig()
        try:
            first = await tick(hq, client, progress, cfg)
            assert f"extraction:{op}" in [a.key for a in first] and progress.freed == ["T1"]
            assert not {"scrap:C1", "scrap:P1", "scrap:T1", "scrap:ST1"} & {a.key for a in first}
            for _ in range(20):
                await wait_for(lambda: all(s.kind != "scrap_ship" for s in hq.supervisor.running()), limit=100_000)
                if not EXTRACTORS & set(hq.server.ships) and not progress.freed:
                    break
                await tick(hq, client, progress, cfg)
        finally:
            await client.close()
        assert sorted(hq.server.scrapped) == sorted(EXTRACTORS)
        assert {"C1", "P1", "T1", "ST1", "ST2"} <= set(hq.server.ships) and progress.freed == []
        assert hq.supervisor.get(op).finished


async def test_it_can_be_switched_off():
    async with running_hq(server=scrap_world(), with_budget=True) as hq:
        assert (await hq.http.post("/actors", json={"kind": "fetch_agent"})).is_success
        await wait_for(lambda: hq.cache.reader.agent() is not None, limit=100_000)
        client = ExpandHq("http://hq", httpx.ASGITransport(app=hq.app))
        try:
            assert await tick(hq, client, ExpandProgress(agent=TOKEN), ExpandConfig(scrap_extractors=False)) == []
        finally:
            await client.close()
