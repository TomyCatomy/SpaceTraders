"""HQ /explore and starting exploration with POST /actors and the explore job."""
from support.explore import A, H, fan, until, world
from support.hq import running_hq

from actors.explore import ExploreState, explore_job
from actors.explore.purchases import _allowed
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.operations.kinds import kind_info
from actors.operations.live import checked


def probe_info(symbol: str = "P1") -> ShipInfo:
    return ShipInfo(symbol=symbol, role="SATELLITE", frame="FRAME_PROBE", system=H, waypoint="X1-H-G",
                    nav_status="IN_ORBIT", fuel_capacity=0)


async def test_post_actors_starts_exploration_and_get_explore_shows_it():
    server = world({H: [A], A: [H]})
    async with running_hq(server=server) as hq:
        assert (await hq.http.get("/explore")).json() == []
        body = {"kind": "explore", "probes": ["P1"], "keep_scouting": False}
        response = await hq.http.post("/actors", json=body)
        assert response.status_code == 201, response.text
        await until(lambda: any(a["kind"] == "explore" and a["phase"] == "PLAN" and a.get("systems")
                                and len(a["systems"]) == 2 for a in hq.dispatcher.actors()))
        [view] = (await hq.http.get("/explore")).json()
        assert sorted(s["system"] for s in view["systems"]) == [A, H]
        assert {p["ship"] for p in view["probes"]} >= {"P1"} and view["frontier"] == []
        first = next(s for s in view["systems"] if s["system"] == H)
        assert first["claimed_by"] == "P1" and first["reached"] and "first_read_complete" in first


def test_the_explore_job_takes_probes_and_declines_while_one_runs():
    assert "explore" in JOBS and JOBS.get("explore").factory is explore_job
    context = JobContext(now=fan().clock.now(), cache=_Cached())
    state = explore_job(probe_info(), {"probes": ["P2", "P1"], "max_probe_price": 70_000, "poll": 60}, context)
    assert isinstance(state, ExploreState) and state.probes == ["P1", "P2"] and state.max_probe_price == 70_000
    assert state.poll.total_seconds() == 60 and "explore" in state.claims()
    running = JobContext(now=context.now, cache=_Cached(), leases={"explore": ["x"]})
    assert explore_job(probe_info(), {}, running) is None
    hauler = probe_info().model_copy(update={"role": "HAULER", "fuel_capacity": 80})
    assert explore_job(hauler, {}, context) is None
    assert explore_job(probe_info(), {}, JobContext(now=context.now)) is None  # no cache


class _Cached:
    reader = object()


async def test_max_spend_holds_the_probe_orders_to_what_is_left():
    state = ExploreState(probes=["P1"], max_spend=100_000, spent=30_000)
    assert _allowed(state, {}, None) == 70_000 and _allowed(state, {}, 40_000) == 40_000
    assert _allowed(ExploreState(probes=["P1"]), {}, None) is None
    assert checked(kind_info("explore"), {"max_spend": 5}) == {"max_spend": 5}
