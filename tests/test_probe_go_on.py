"""Probes a system can be read without go on at once; those it needs stay and are not counted as free."""
from support.explore import A, H

from actors.explore import ExploreState, ProbeRec, Step, SystemRec
from actors.explore.needs import available, extra


def reading(*ships: str) -> ExploreState:
    state = ExploreState()
    state.systems = {H: SystemRec(system=H, claimed_by="P1", depth=0, reached=True, bought=True)}
    state.fleet = {ship: ProbeRec(ship=ship, system=H, role="onward" if ship != "P1" else "stay",
                                  step=Step.SCOUTING) for ship in ships}
    return state


def test_only_probes_beyond_the_need_are_free_for_other_systems():
    state = reading("P1", "P2", "P3")
    need = {H: 2}
    assert [extra(state, p, need) for p in state.fleet.values()] == [False, False, True]
    assert available(state, need) == 1 and available(state, {H: 3}) == 0
    assert available(state, {A: 1}) == 2  # nothing known of this system: its new probes count as free
