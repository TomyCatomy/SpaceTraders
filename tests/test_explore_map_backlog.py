"""A long map backlog must not hold up the probes: Explore decides every MAP_BATCH reads."""
from support.explore import H, explore, gate, world

from actors.explore import ExploreState, GateRec, ProbeRec, Step, SystemRec
from actors.explore.actor import Explore
from actors.explore.mapping import MAP_BATCH, next_read
from actors.explore.moves import send
from actors.explore.state import ExplorePhase
from client.scheduler import Priority
from runtime.actor import Call, StepContext
from runtime.clock import FakeClock
from runtime.state import Status


def test_mapping_returns_to_planning_after_a_batch():
    s = ExploreState(to_map=[f"X1-{n}" for n in range(20)])
    ctx = StepContext(api=None, clock=FakeClock())
    outcomes = [next_read(s, ctx) for _ in range(MAP_BATCH + 1)]
    assert all(isinstance(o, Call) for o in outcomes[:MAP_BATCH])
    assert outcomes[MAP_BATCH] is ExplorePhase.PLAN and s.busy_until == ctx.clock.now()


def test_a_ready_probe_is_not_settled_while_there_is_more_to_map():
    probe = ProbeRec(ship="P1", system=H, role="onward", step=Step.READY)
    s = ExploreState(fleet={"P1": probe}, gates={H: GateRec(gate=gate(H), built=True)}, to_map=[H],
                     systems={H: SystemRec(system=H, claimed_by="P1", depth=0, reached=True)})
    assert send(s, probe) == [] and probe.step is Step.READY
    s.to_map = []
    assert send(s, probe) == [] and probe.step is Step.SETTLED


async def test_more_neighbours_than_a_batch_are_all_claimed():
    others = [f"X1-N{n}" for n in range(MAP_BATCH + 4)]
    server = world({H: others, **{system: [H] for system in others}}, yards={H: 20_000})
    final, _ = await explore(server, ExploreState(probes=["P1"], handover=False, keep_scouting=False))
    assert final.status is Status.DONE, final.last_error
    assert set(final.systems) == {H, *others} and not final.to_map and not final.neighbour_todo
    assert Explore.priority == Priority.AHEAD
