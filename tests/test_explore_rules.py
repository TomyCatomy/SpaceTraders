"""Explore's rules: wait for the first read, never share a target, keep the credit floor, skip outliers."""
from support.explore import A, B, C, H, chain, explore, fan, gate, market, world
from test_explore_basic import jumps_into, new_probes, state

from actors.explore import ExploreState, ProbeRec, Step, SystemRec, candidates
from actors.explore.moves import send
from actors.explore.state import GateRec
from runtime.state import Status


def first_jump(server) -> int:
    return next(i for i, call in enumerate(server.calls) if call.endswith("/jump"))


async def test_onward_probes_leave_only_once_the_first_read_is_complete():
    server = fan(markets={H: 3})
    final, _ = await explore(server, state())
    assert final.status is Status.DONE, final.last_error
    before = server.calls[:first_jump(server)]
    for symbol in (market(H), market(H) + "2", market(H) + "3"):
        assert f"GET /systems/{H}/waypoints/{symbol}/market" in before, symbol
    assert f"GET /systems/{H}/waypoints/{market(H)}/shipyard" in before


async def test_two_probes_never_target_the_same_system():
    server = fan()
    final, _ = await explore(server, state())
    claimed = [rec.claimed_by for rec in final.systems.values()]
    assert len(claimed) == len(set(claimed)) == 4
    dests = [dest for _, _, dest in server.jumps]
    assert len(dests) == len(set(dests)) == 3


def test_claims_in_one_round_go_to_different_systems():
    s = ExploreState(probes=[], max_systems=10)
    s.systems[H] = SystemRec(system=H, claimed_by="P0", depth=0, reached=True, mapped=True)
    s.gates[H] = GateRec(gate=gate(H), built=True, links={A: gate(A), B: gate(B)})
    s.gates.update({A: GateRec(gate=gate(A), built=True), B: GateRec(gate=gate(B), built=True)})
    for ship in ("P1", "P2", "P3"):
        s.fleet[ship] = ProbeRec(ship=ship, system=H, role="onward", step=Step.READY)
    trips = [send(s, s.fleet[ship]) for ship in ("P1", "P2", "P3")]
    assert [t[0].dest for t in trips[:2]] == [gate(A), gate(B)] and trips[2] == []  # the third has nowhere to go
    assert s.fleet["P3"].step is Step.SETTLED and set(s.systems) == {H, A, B}
    assert candidates(s, H) == {}


async def test_the_credit_floor_stops_purchases():
    server = fan(credits=510_000)  # a probe (20,000) would leave 490,000: below the floor
    final, _ = await explore(server, state())
    assert final.status is Status.DONE and final.bought == 0 and new_probes(server) == []
    assert server.credits == 510_000 and server.jumps == [] and set(final.systems) == {H}


async def test_the_floor_allows_what_fits_above_it():
    server = fan(credits=535_000)  # one probe (-> 515,000), not a second (-> 495,000)
    final, _ = await explore(server, state())
    assert final.bought == 1 and len(new_probes(server)) == 1
    assert final.credits is not None and server.credits >= 500_000


async def test_a_yard_asking_several_times_the_usual_price_is_skipped():
    server = chain(yards={H: 20_000, A: 150_000}, credits=3_000_000)
    final, _ = await explore(server, state(max_probe_price=1_000_000))
    assert final.status is Status.DONE, final.last_error
    assert final.bought == 3 and final.spent == 60_000  # every probe from H; A's 150,000 was refused
    assert set(final.systems) == {H, A, B, C}


async def test_a_price_over_max_probe_price_is_never_paid():
    server = fan(yards={H: 90_000})
    final, _ = await explore(server, state(max_probe_price=60_000))
    assert final.bought == 0 and new_probes(server) == []  # P1 walks instead: jumps are all it pays for
    assert server.credits == 2_000_000 - 5_000 * len(server.jumps)


async def test_an_unbuilt_gate_is_skipped_but_a_built_one_beyond_is_not_reached_through_it():
    server = world({H: [A, "X1-U"], A: [H], "X1-U": [H, C], C: ["X1-U"]}, unbuilt=("X1-U",))
    final, _ = await explore(server, state())
    assert final.status is Status.DONE and set(final.systems) == {H, A}
    assert not jumps_into(server, "X1-U") and not jumps_into(server, C)


async def test_probes_per_system_overrides_the_neighbour_count():
    server = fan()
    final, _ = await explore(server, state(probes_per_system=1, max_systems=3))
    assert final.bought == 2 and final.status is Status.DONE and len(final.systems) == 3  # H, A, and one more
