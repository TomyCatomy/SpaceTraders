"""A free probe claims the system with the most markets per jump first."""
from support.explore import A, B, C, explore, fan, gate
from test_explore_basic import state

from actors.explore import ExploreState, GateRec
from actors.explore.graph import best
from runtime.state import Status


async def test_a_lone_probe_goes_to_the_system_with_the_most_markets_first():
    server = fan(markets={C: 4, B: 2}, yards={})
    final, _ = await explore(server, state())
    assert final.status is Status.DONE, final.last_error
    assert [dest for _, _, dest in server.jumps][0] == gate(C)


def test_many_markets_far_beat_few_near_only_per_jump():
    few, many = GateRec(gate="a", built=True, markets=3), GateRec(gate="b", built=True, markets=27)
    known = ExploreState(gates={A: few, B: many})
    assert best(known, {A: [A], B: ["x", "y", B]}) == B
    assert best(known, {A: [A], B: ["x"] * 11}) == A
    assert best(known, {}) is None
