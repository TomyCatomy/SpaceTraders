"""HQ /systems/{s}/scouting: the probes of a system, their shares, and the first read's progress."""
import asyncio

from support.hq import running_hq
from support.scout import GRID, grid_coords, grid_world

from actors.fetch import FetchWaypointsState
from actors.scout import ScoutProbeState

MARKETS = sorted(grid_coords())


async def test_scouting_shows_probes_shares_and_first_read_progress():
    async with running_hq(server=grid_world({"P1": f"{GRID}-G00", "P2": f"{GRID}-G32"})) as hq:
        empty = (await hq.http.get(f"/systems/{GRID}/scouting")).json()
        assert empty == {"system": GRID, "first_read": None, "probes": [], "unscouted": []}
        fetch = FetchWaypointsState(system=GRID, max_age=None)
        hq.supervisor.add(fetch)
        await hq.supervisor.wait(fetch.actor_id)
        probe = ScoutProbeState(ship="P1", system=GRID, markets=MARKETS[:6], balanced=True, max_rounds=1,
                                paused=True)  # held still while we look
        hq.supervisor.add(probe)
        body = (await hq.http.get(f"/systems/{GRID}/scouting")).json()
        assert body["unscouted"] == MARKETS[6:] and body["first_read"]["markets"] == 12
        assert not body["first_read"]["complete"] and body["first_read"]["markets_priced"] == 0
        [view] = body["probes"]
        assert view["ship"] == "P1" and view["markets"] == MARKETS[:6] and sorted(view["target"]) == MARKETS
        await hq.supervisor.resume(probe.actor_id)
        await hq.supervisor.wait(probe.actor_id)  # alone, it took every market at its first re-cut and read them
        await asyncio.sleep(0)
        body = (await hq.http.get(f"/systems/{GRID}/scouting")).json()
        assert body["probes"] == [] and body["first_read"]["complete"] and body["unscouted"] == MARKETS
