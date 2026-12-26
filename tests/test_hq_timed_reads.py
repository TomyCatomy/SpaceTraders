"""HQ's timed reads: a wanted market is read shortly before its moment where a ship is, within the rate, a probe is
sent where none is, and `/scouting/wanted` takes and shows the requests."""
import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta

from support.hq import running_hq
from support.scout import market_get, world

from actors.fetch import FetchMarketState, FetchShipState, FetchWaypointsState
from actors.scout import ScoutProbeState
from actors.timed_reads import Board, Want
from harness.crash import make_api
from hq.timed_reads import TimedReads, TimedSettings
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.store import StateStore
from runtime.supervisor import Supervisor

M1, M2, M3, M4 = (f"X1-TEST-M{i}" for i in range(1, 5))


@asynccontextmanager
async def service(per_minute: int = 10, probes=("P1", "P2")):  # step-lint: allow (hands HQ's service its API)
    """Timed reads on `world()`, with the waypoints and `probes` cached."""
    server, store = world(), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    api, board = make_api(server.transport()), Board()
    async with Supervisor(StepContext(api, server.clock, cache=cache, errands=board), store) as supervisor:
        for state in (FetchWaypointsState(system="X1-TEST"), *(FetchShipState(ship=p) for p in probes)):
            supervisor.add(state)
            await supervisor.wait(state.actor_id)
        server.calls.clear()
        yield TimedReads(board, api, cache, supervisor, server.clock, TimedSettings(per_minute)), server


def want(server, market: str, seconds: float) -> Want:
    by = server.clock.now() + timedelta(seconds=seconds)
    return Want(market, by, by + timedelta(seconds=300))


async def ticked(timed: TimedReads) -> None:
    await timed.tick()
    await asyncio.gather(*timed._reading.values())


async def test_a_market_is_read_shortly_before_its_moment_and_only_once():
    async with service() as (timed, server):
        wanted = want(server, M1, 600)
        timed.want("t", [wanted])
        await ticked(timed)
        assert server.calls == [] and not timed.fresh(wanted)
        server.clock.advance(545)
        await ticked(timed)
        await ticked(timed)
        assert server.calls == [market_get(M1)] and timed.fresh(wanted) and timed.sent == 1


async def test_reads_stay_within_the_rate():
    async with service(per_minute=1) as (timed, server):
        timed.want("t", [want(server, M1, 30), want(server, M4, 40)])
        await ticked(timed)
        await ticked(timed)
        assert server.calls == [market_get(M1)]
        server.clock.advance(61)
        await ticked(timed)
        assert server.calls[-1] == market_get(M4)


async def test_switched_off_nothing_is_read_and_no_probe_sent():
    async with service(per_minute=0) as (timed, server):
        timed.want("t", [want(server, M1, 30), want(server, M2, 100)])
        await ticked(timed)
        assert server.calls == [] and timed.board.errands == {}


class StillClock(FakeClock):
    """Time stands still: a sleeper sleeps until cancelled or woken."""

    async def sleep(self, seconds: float) -> None:
        if seconds > 0:
            await asyncio.get_running_loop().create_future()


async def test_a_sleeping_probe_is_woken_and_sent_where_no_ship_is():
    async with service() as (timed, server):
        server.clock.__class__ = StillClock
        probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=[M1], refresh=timedelta(hours=1))
        timed.supervisor.add(probe)
        for _ in range(2000):
            await asyncio.sleep(0)
            leaf = next(iter(timed.supervisor.running())).active_path()[-1]
            if leaf.kind == "scout_probe" and leaf.busy_until is not None:
                break
        assert leaf.busy_until is not None  # asleep until its next round
        timed.want("t", [want(server, M2, 300)])
        await timed.tick()
        assert timed.board.errands["P1"].market == M2
        for _ in range(2000):
            await asyncio.sleep(0)
            if "POST /my/ships/P1/navigate" in server.calls:
                break
        state = next(iter(timed.supervisor.running()))
        assert state.errand and state.current == M2 and "POST /my/ships/P1/navigate" in server.calls
        await timed.supervisor.cancel(probe.actor_id)


async def test_the_route_replaces_and_shows_an_owners_reads():
    async with running_hq() as hq:
        assert (await hq.http.get("/scouting/wanted")).json()["code"] == "no_timed_reads"
        services = hq.app.state.hq
        services.timed = TimedReads(Board(), None, hq.cache, hq.supervisor, hq.server.clock)
        read = {"market": M1, "by": (hq.server.clock.now() + timedelta(minutes=9)).isoformat()}
        put = await hq.http.put("/scouting/wanted/haul", json={"reads": [read]})
        assert put.status_code == 200, put.text
        (row,) = (await hq.http.get("/scouting/wanted")).json()["reads"]
        assert (row["market"], row["fresh"], row["probe"]) == (M1, False, None)
        assert (await hq.http.put("/scouting/wanted/haul", json={"reads": []})).json()["reads"] == []


async def test_a_read_kept_by_the_actors_counts_as_fresh():
    async with service() as (timed, server):
        state = FetchMarketState(system="X1-TEST", waypoint=M1, max_age=None)
        timed.supervisor.add(state)
        await timed.supervisor.wait(state.actor_id)
        assert timed.fresh(want(server, M1, 200)) and not timed.fresh(want(server, M1, 600))


async def test_a_read_that_brought_no_prices_is_not_repeated_at_once():
    async with service() as (timed, server):
        server.ships["P1"].location = M2  # the cache still has it at M1
        timed.want("t", [want(server, M1, 30)])
        await ticked(timed)
        await ticked(timed)
        assert server.calls == [market_get(M1)]
        server.clock.advance(31)
        await ticked(timed)
        assert server.calls == [market_get(M1)] * 2
