"""A new exploration takes over a FAILED one: its systems and probes, nothing discovered or bought again."""
from support.explore import A, B, C, H, add_probe, chain, gate, market, running, sql_cache

from actors.buy_ships import BuyShipsState
from actors.explore import ExploreState, ProbeRec, Step, SystemRec
from actors.explore.leg import ScoutLegState
from actors.explore.state import PROBE
from harness.crash import assert_crash_safe
from runtime.state import Status


def dead_world():
    server = chain()
    for ship, where in (("P2", market(H)), ("P3", market(A)), ("P4", gate(B))):
        add_probe(server, ship, where)
    return server


def claim(system, ship, depth, reached=True):
    return SystemRec(system=system, claimed_by=ship, depth=depth, reached=reached, bought=reached)


def rec(ship, system, step, child=None, **kw):
    return ProbeRec(ship=ship, system=system, role="stay", step=step, child=child, **kw)


def dead() -> list:
    """It failed while P2's lasting leg ran on, P3's had failed and P4 was on the way to B."""
    old = ExploreState(
        actor_id="old", status=Status.FAILED, probes=["P2"], handover=False, spent=60_000, bought=3,
        systems={H: claim(H, "P2", 0), A: claim(A, "P3", 1), B: claim(B, "P4", 2, reached=False)},
        fleet={"P2": rec("P2", H, Step.SETTLED, "orphan"), "P3": rec("P3", A, Step.SCOUTING, "gone", failures=3),
               "P4": rec("P4", A, Step.TRAVELLING, target=B)})
    return [old, ScoutLegState(actor_id="orphan", parent_id="old", ship="P2", system=H, forever=True)]


def seeded(store):
    for state in dead():
        if store.get(state.actor_id) is None:
            store.save(state)
    return sql_cache(store)


def successor() -> ExploreState:
    return ExploreState(probes=["P1"], handover=False, keep_scouting=False)


def assert_took_over(final) -> None:
    assert final.status is Status.DONE, final.last_error
    assert final.inherited == ["old"] and set(final.fleet) >= {"P1", "P2", "P3", "P4"}
    assert set(final.systems) == {H, A, B, C} and all(s.reached for s in final.systems.values())
    assert (final.spent, final.bought) == (60_000, 3)  # nothing bought again


async def test_a_failed_explorations_systems_and_probes_are_taken_over():
    async with running(dead_world()) as (supervisor, _):
        seeded(supervisor.store)
        explorer = successor()
        supervisor.add(explorer)
        final = await supervisor.wait(explorer.actor_id)
        assert supervisor.store.get("orphan").status is Status.CANCELLED
    assert_took_over(final)


async def test_a_running_one_takes_over_after_a_restart_and_drops_its_purchase():
    server = dead_world()
    order = BuyShipsState(actor_id="order", parent_id="new", order={PROBE: 5}, ship="P1", system=H, local=True,
                          max_unit_price=1)  # never bought: waits for a price it will not get
    useless = ExploreState(actor_id="new", phase="PLAN", probes=["P1"], handover=False, keep_scouting=False,
                           systems={H: claim(H, "P1", 0)}, children=["order"], wait_any=True,
                           fleet={"P1": rec("P1", H, Step.ARRIVED, "order", supply=5, ordering=5)})
    async with running(server) as (supervisor, _):
        seeded(supervisor.store)
        supervisor.store.save_many([useless, order])
        supervisor.resume_all()
        final = await supervisor.wait("new")
        assert supervisor.store.get("order").finished
    assert_took_over(final)
    assert not final.supply_blocked


async def test_it_is_taken_over_once():
    async with running(dead_world()) as (supervisor, _):
        seeded(supervisor.store)
        supervisor.store.save(ExploreState(actor_id="second", status=Status.CANCELLED, inherited=["old"]))
        explorer = successor()
        supervisor.add(explorer)
        final = await supervisor.wait(explorer.actor_id)
    assert final.inherited == [] and "P3" not in final.fleet


async def test_taking_over_is_crash_safe():
    # where the parallel probes end up depends on their timing: not compared
    report = await assert_crash_safe(dead_world, successor, cache=seeded,
                                     compare=lambda snapshot: {k: v for k, v in snapshot.items() if k != "ships"})
    assert report.reference_calls > 0
