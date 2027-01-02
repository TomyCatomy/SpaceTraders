"""A probe is taken from a system only if it did without it for `spare_after`; else the short one gets a new probe."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from support.explore import A, B, H

from actors.buy_ships import BuyShipsState
from actors.explore import ExploreState, GateRec, ProbeRec, Step, SystemRec
from actors.explore.decide import decide
from actors.explore.need_history import UNKNOWN
from actors.travel import TravelState
from runtime.cache.views import ShipPrice
from runtime.state.copying import copy_state

T0 = datetime(2026, 1, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


class Yard:
    """Only H sells probes; nothing else is cached."""

    def waypoints(self, system):
        return None

    def good_rows(self):
        return []

    def waypoints_with_trait(self, system, trait):
        return []

    def markets(self, system):
        return []

    def jump_cooldown(self, origin, dest):
        return None

    def ship_prices(self, ship_type, system=None):
        return [ShipPrice(f"{H}-M", H, ship_type, 20_000, None, None, None)] if system in (None, H) else []


def test_a_system_is_spare_only_beyond_the_most_it_needed_lately():
    state = ExploreState(spare_after=7200)
    assert state.recall({A: 1}, T0) == {A: UNKNOWN}  # nothing is known of the time before
    assert state.recall({A: 3}, T0 + HOUR) == {A: UNKNOWN}
    assert state.recall({A: 1}, T0 + 2 * HOUR) == {A: 3}
    assert state.recall({A: 2}, T0 + 2.5 * HOUR) == {A: 3}
    assert state.recall({A: 1}, T0 + 3 * HOUR) == {A: 2}  # the 3 was too long ago
    assert state.recall({A: 1}, T0 + 4 * HOUR) == {A: 2}
    assert state.recall({A: 1, B: 0}, T0 + 4.5 * HOUR) == {A: 1, B: 0}  # a system reached later had no need before
    assert state.recall({A: 1}, T0 + 8 * HOUR) == {A: UNKNOWN}  # not watched for longer than the window


def test_the_history_survives_a_store_and_a_step_copy():
    state = ExploreState()
    state.recall({A: 1}, T0)
    state.recall({A: 0}, T0 + HOUR)
    for found in (ExploreState.model_validate_json(state.model_dump_json()), copy_state(state)):
        assert found.need_seen == {A: {1: T0, 0: T0 + HOUR}} and found.need_since == T0


def three(spare_after: float) -> ExploreState:
    """H (selling probes), A and B claimed; one probe in H, two in A, none in B."""
    state = ExploreState(spare_after=spare_after, handover=False, keep_scouting=False)
    state.systems = {s: SystemRec(system=s, claimed_by="P1", depth=0, reached=True, mapped=True, bought=True)
                     for s in (H, A, B)}
    state.gates = {s: GateRec(gate=f"{s}-G", built=True, links={o: f"{o}-G" for o in (H, A, B) if o != s})
                   for s in (H, A, B)}
    for ship, system in [("P1", H), ("P2", A), ("P3", A)]:
        state.fleet[ship] = ProbeRec(ship=ship, system=system, role="stay", step=Step.SETTLED)
    return state


async def round_(state: ExploreState, monkeypatch, at: datetime, **need: int) -> list:
    found = {{"h": H, "a": A, "b": B}[k]: v for k, v in need.items()}

    async def needs(*args):
        return found

    monkeypatch.setattr("actors.explore.decide.needs", needs)
    ctx = SimpleNamespace(clock=SimpleNamespace(now=lambda: at), supervisor=None)
    return await decide(state, ctx, Yard())


@pytest.mark.parametrize("spare_after, moved", [(0, True), (7200, False)])
async def test_a_probe_lately_needed_stays_and_one_is_bought(monkeypatch, spare_after, moved):
    state = three(spare_after)
    assert await round_(state, monkeypatch, T0, h=1, a=2, b=0) == []
    new = await round_(state, monkeypatch, T0 + HOUR / 12, h=1, a=1, b=1)  # the needs flip
    trips = [c.ship for c in new if isinstance(c, TravelState)]
    orders = [c.order for c in new if isinstance(c, BuyShipsState)]
    assert (trips, orders) == ((["P2"], []) if moved else ([], [{"SHIP_PROBE": 1}]))


async def test_a_probe_long_spare_is_moved_and_nothing_is_bought(monkeypatch):
    state = three(7200)
    for n in range(3):
        assert await round_(state, monkeypatch, T0 + n * HOUR, h=1, a=1, b=0) == []
    new = await round_(state, monkeypatch, T0 + 3 * HOUR, h=1, a=1, b=1)
    assert [(type(c), c.ship) for c in new] == [(TravelState, "P2")] and state.fleet["P2"].target == B
