"""An exploration of hundreds of systems decides in seconds: one search serves many yards, needs are remembered."""
import random
from types import SimpleNamespace

import pytest
from support.explore import H

from actors.explore import (
    ExploreState,
    GateRec,
    ProbeRec,
    Step,
    SystemRec,
    candidates,
    frontier,
    graph,
    need_memo,
    reachable,
)
from actors.explore.balance import _worth, dispatch
from actors.explore.graph import hops, one_map, open_neighbours
from actors.jump import DEFAULT_ANTIMATTER_PRICE
from runtime.supervisor import Supervisor


def web(seed: int, size: int = 40, claimed: int = 30) -> ExploreState:
    """Systems linked at random, the first `claimed` of them ours."""
    rng = random.Random(seed)
    names = [f"X1-{n}" for n in range(size)]
    state = ExploreState(max_systems=1000, max_depth=1000)
    state.systems = {s: SystemRec(system=s, claimed_by="P", depth=0, reached=True, mapped=n % 9 != 8)
                     for n, s in enumerate(names[:claimed])}
    state.gates = {s: GateRec(gate=f"{s}-G", built=rng.random() > 0.1,
                              links={o: f"{o}-G" for o in rng.sample(names, 3)}, markets=rng.randrange(5))
                   for s in names}
    return state


class Yards:
    """Every system of `yards` sells probes at 20,000."""

    def __init__(self, yards: list[str]):
        self.yards = set(yards)

    def ship_prices(self, ship_type, system=None):
        known = self.yards if system is None else self.yards & {system}
        return [SimpleNamespace(purchase_price=20_000) for _ in known]


@pytest.mark.parametrize("seed", range(5))
def test_one_search_from_all_the_yards_finds_what_a_search_from_each_does(seed):
    state = web(seed)
    origins = list(state.systems)[:7]
    with one_map():
        for target in state.gates:
            each = [len(path) for y in origins if (path := reachable(state, y).get(target)) is not None]
            assert hops(state, origins, target) == min(each, default=None)


@pytest.mark.parametrize("seed", range(5))
def test_the_frontier_is_the_candidates_next_to_the_claimed_systems(seed):
    state = web(seed)
    for max_depth in (0, 1000):
        state.max_depth = max_depth
        found = {o for s in state.systems for o in candidates(state, s) if reachable(state, s)[o] == [o]}
        assert set(frontier(state)) == found
        assert all(open_neighbours(state, s) == len(found & set(state.gates[s].links)) for s in state.systems
                   if state.systems[s].mapped and state.gates[s].built)


def test_a_jump_count_no_yard_can_beat_is_not_worth_it():
    state = web(1)
    target = "X1-1"
    near = hops(state, ["X1-0"], target)
    jumps = 20_000 // DEFAULT_ANTIMATTER_PRICE + near
    assert _worth(state, Yards(["X1-0"]), jumps, target)
    assert not _worth(state, Yards(["X1-0"]), jumps + 1, target)


def test_many_spare_probes_and_yards_search_the_map_once_per_origin(monkeypatch):
    state = web(2)
    places = list(state.systems)[:5]
    state.fleet = {f"P{n}": ProbeRec(ship=f"P{n}", system=places[n % 5], role="stay", step=Step.SETTLED)
                   for n in range(100)}
    searched = []
    real = graph._search
    monkeypatch.setattr(graph, "_search", lambda s, origin: searched.append(origin) or real(s, origin))
    need = dict.fromkeys(list(state.systems)[10:], 1)
    with one_map():
        for probe in list(state.fleet.values()):
            dispatch(state, Yards(list(state.systems)), probe, need, spare=True)
    assert len(searched) == len(set(searched)) <= len(places)


def test_a_need_is_remembered_only_once_every_market_is_read(monkeypatch):
    asked, read, clock = [], {H: False}, [0.0]
    monkeypatch.setattr(need_memo, "probe_need", lambda reader, system, refresh, tiers: asked.append(system) or 2)
    monkeypatch.setattr(need_memo, "read_through", lambda reader, system: read[system])
    monkeypatch.setattr(need_memo.time, "monotonic", lambda: clock[0])
    reader = type("Reader", (), {})()

    def need(refresh: float = 60) -> int:
        return need_memo.NeedMemo(reader, refresh, None).need(reader, H)

    assert need() == need() == 2 and len(asked) == 2  # a market never read: asked again
    read[H] = True
    assert need() == need() == 2 and len(asked) == 3
    need(refresh=30)
    assert len(asked) == 4
    clock[0] = need_memo.KEEP
    need()
    assert len(asked) == 5


def test_a_snapshot_survives_an_actor_starting_while_it_is_taken():
    """Sync HQ routes take it from a worker thread while the loop starts and ends actors."""
    supervisor = object.__new__(Supervisor)

    def dump(mode):
        supervisor._runners[len(supervisor._runners)] = runner
        return {}

    runner = SimpleNamespace(state=SimpleNamespace(model_dump=dump))
    supervisor._runners = {0: runner, 1: runner}
    assert supervisor.snapshot() == [{}, {}]
