"""Explore with `keep_scouting`: settled probes scout for good; with a dispatcher, new probes are held, then claimed."""
from datetime import timedelta

from support.explore import A, B, H, chain, fan, running, until

from actors.explore import ExploreState, ScoutLegState, Step
from actors.members import MembersControl
from runtime.leases import ship_lease
from runtime.state import Status


def legs(supervisor) -> list[ScoutLegState]:
    return [s for s in supervisor.running() if isinstance(s, ScoutLegState)]


async def test_settled_probes_keep_scouting_and_a_supply_order_cancels_the_buyers_leg():
    server = chain()
    async with running(server) as (supervisor, _):
        explore = ExploreState(probes=["P1"], handover=False)
        supervisor.add(explore)
        def settled() -> bool:
            fleet = supervisor.get(explore.actor_id).fleet
            return len(fleet) == 4 and all(p.step is Step.SETTLED and p.child for p in fleet.values())
        await until(settled)
        state = supervisor.get(explore.actor_id)
        assert state.status is Status.RUNNING and sorted(state.systems) == [A, B, "X1-C", H]
        assert sorted(leg.ship for leg in legs(supervisor)) == sorted(state.fleet) and all(leg.forever
                                                                                           for leg in legs(supervisor))
        await supervisor.cancel(explore.actor_id)
        assert supervisor.get(explore.actor_id).status is Status.CANCELLED and legs(supervisor) == []


async def test_bought_probes_are_held_for_explore_when_a_dispatcher_runs():
    server = fan()
    async with running(server, with_dispatcher=True) as (supervisor, dispatcher):
        explore = ExploreState(probes=["P1"], keep_scouting=False)
        supervisor.add(explore)
        final = await supervisor.wait(explore.actor_id)
        assert final.status is Status.DONE, final.last_error
        bought = sorted(s for s in server.ships if s.startswith("TESTER"))
        assert len(bought) == 3 and sorted(final.fleet) == ["P1", *bought]
        held = dispatcher._dispatcher_state().held  # the dispatcher never gave them a job of its own
        assert set(bought) <= set(held) and server.jumps and len(server.jumps) == 3


async def test_lasting_legs_read_at_the_re_read_age_and_are_restarted_when_it_changes():
    server = fan()
    async with running(server) as (supervisor, _):
        explore = ExploreState(probes=["P1"], handover=False, poll=timedelta(seconds=30))
        supervisor.add(explore)

        def explore_age() -> timedelta:
            return supervisor.get(explore.actor_id).target_age()

        def reading_every(seconds: float) -> bool:
            found = legs(supervisor)
            return len(found) == 4 and all(x.forever and x.refresh == timedelta(seconds=seconds)
                                        and x.reread == explore_age() for x in found)

        await until(lambda: reading_every(3000))
        await supervisor.update(explore.actor_id, lambda s: setattr(s, "reread_age", 7200.0))
        await until(lambda: reading_every(6000))
        assert supervisor.get(explore.actor_id).status is Status.RUNNING
        await supervisor.cancel(explore.actor_id)


async def test_a_settled_probe_taken_out_is_let_go():
    async with running(chain()) as (supervisor, _):
        explore = ExploreState(probes=["P1"], handover=False)
        supervisor.add(explore)

        def settled() -> bool:
            fleet = supervisor.get(explore.actor_id).fleet
            return len(fleet) == 4 and all(p.step is Step.SETTLED and p.child for p in fleet.values())
        await until(settled)
        await MembersControl(supervisor, dict).remove(explore.actor_id, ships=["P1"])
        await until(lambda: ship_lease("P1") not in supervisor.leases.snapshot())
        await supervisor.cancel(explore.actor_id)
