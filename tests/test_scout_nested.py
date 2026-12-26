"""Probes that other actors run as sub-actors (exploration legs) are seen: they split a system's markets."""
from types import SimpleNamespace

from support.explore import H, sql_cache, world

from actors.explore import ExploreState, ProbeRec, Step, SystemRec
from actors.explore.leg import ScoutLegState, _starting
from actors.explore.needs import needs
from actors.fetch import FetchWaypointsState
from actors.scout import ScoutProbeState, scouting_probes, system_shares
from harness.crash import run_actor
from runtime.store import StateStore


async def waypoints(markets: int):
    server, store = world({H: []}, markets={H: markets}), StateStore.in_memory()
    cache = sql_cache(store)
    await run_actor(server, store, FetchWaypointsState(system=H, max_age=None), cache=lambda _: cache)
    return cache.reader


def leg(ship: str, at: str, reading: list[str] | None = None) -> ScoutLegState:
    state = ScoutLegState(ship=ship, system=H, at=at)
    if reading:
        state.sub = ScoutProbeState(ship=ship, system=H, markets=reading, balanced=True)
    return state


async def test_probes_inside_exploration_legs_split_the_markets():
    reader = await waypoints(6)
    known = reader.waypoints(H).value
    everything = sorted(w.symbol for w in known if any(t.symbol == "MARKETPLACE" for t in w.traits or []))
    legs = [leg(ship, everything[0], everything) for ship in ("P1", "P2", "P3")]
    assert [p.ship for p in scouting_probes(legs, H)] == ["P1", "P2", "P3"]
    shares = system_shares(H, known, legs)
    taken = [market for share in shares.values() for market in share]
    assert len(shares) == 3 and sorted(taken) == everything


async def test_legs_that_start_together_cut_the_same_split():
    reader = await waypoints(6)
    known = reader.waypoints(H).value
    start = f"{H}-M"
    legs = [leg(ship, start) for ship in ("P1", "P2", "P3")]
    shares = [system_shares(H, known, legs, _starting(one, legs))[one.ship] for one in legs]
    assert len({tuple(share) for share in shares}) == 3
    assert len({market for share in shares for market in share}) == sum(map(len, shares))


async def test_a_system_being_read_for_the_first_time_is_sized():
    reader = await waypoints(3)
    state = ExploreState(reread_age=1)
    state.systems = {H: SystemRec(system=H, claimed_by="P1", depth=0, reached=True)}
    state.fleet = {"P1": ProbeRec(ship="P1", system=H, role="stay", step=Step.SCOUTING)}
    ctx = SimpleNamespace(supervisor=SimpleNamespace(running=lambda: []))
    assert (await needs(state, ctx, reader))[H] > 1
    state.reread_age = state.reread_age * 100_000
    assert (await needs(state, ctx, reader))[H] == 1
