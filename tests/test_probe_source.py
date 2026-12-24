"""A probe is bought where it is cheapest to import from, whatever the price, and a short sale blocks only that yard."""
from support.explore import A, B, H

from actors.explore import ExploreState, GateRec, SystemRec
from actors.explore.source import import_cost, plan


class NothingCached:
    def waypoints(self, system):
        return None

    def ship_prices(self, ship_type, system=None):
        return []


def star() -> ExploreState:
    state = ExploreState()
    state.systems = {s: SystemRec(system=s, claimed_by="P1", depth=0, reached=True, mapped=True) for s in (H, A)}
    state.gates = {H: GateRec(gate=f"{H}-G", built=True, links={A: f"{A}-G", B: f"{B}-G"}),
                   A: GateRec(gate=f"{A}-G", built=True, links={H: f"{H}-G"}),
                   B: GateRec(gate=f"{B}-G", built=True)}
    return state


def test_the_jumps_and_the_time_on_the_way_count():
    state, reader = star(), NothingCached()
    assert import_cost(state, reader, H, 30_000, H) == 30_000
    assert import_cost(state, reader, H, 30_000, B) == 35_000
    assert import_cost(state, reader, A, 30_000, B) == 40_000 + 30 * 600  # one cooldown between the two jumps
    assert import_cost(state, reader, B, 30_000, H) is None


def test_the_cheapest_source_wins_and_pays_up_to_the_next_one():
    state, reader = star(), NothingCached()
    assert plan(state, reader, [H, H], {H: 90_000, A: 20_000}) == {A: (2, 90_000 - 5_000)}
    assert plan(state, reader, [H], {H: 90_000, A: 88_000}) == {H: (1, 93_000)}
    assert plan(state, reader, [B], {H: 90_000}) == {H: (1, None)}
