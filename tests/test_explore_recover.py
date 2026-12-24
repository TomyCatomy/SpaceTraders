"""Explore heals probes whose finished child it no longer waits for (states stored by the version that dropped them)."""
from support.explore import A, B, H, add_probe, fan, gate, market, running, sql_cache, until

from actors.buy_ships import BuyShipsState
from actors.buy_ships.handover import Bought
from actors.explore import ExploreState, ProbeRec, Step, SystemRec
from actors.explore.leg import ScoutLegState
from actors.explore.state import PROBE
from actors.travel import TravelState
from harness.crash import assert_crash_safe
from runtime.leases import ship_lease
from runtime.state import Status

BOUGHT = Bought(symbol="P4", ship_type=PROBE, shipyard=market(H), price=20_000)
CHILDREN = [
    TravelState(actor_id="trip", ship="P2", dest=gate(A), status=Status.DONE),
    ScoutLegState(actor_id="leg", ship="P3", system=H, status=Status.DONE),
    BuyShipsState(actor_id="order", order={PROBE: 1}, ship="P1", system=H, local=True, status=Status.DONE,
                  bought=[BOUGHT], spent=20_000),
]


def stuck_world():
    server = fan()
    for ship, where in (("P2", gate(A)), ("P3", market(H)), ("P4", market(H)), ("P5", gate(H))):
        add_probe(server, ship, where)
    return server


def stuck() -> ExploreState:
    """P1's order, P2's trip and P3's leg have finished unseen; P5's trip to B is nowhere (it never left H)."""
    def rec(ship, system, step, child, **kw):
        return ProbeRec(ship=ship, system=system, role="stay", step=step, child=child, **kw)

    def claim(system, ship, reached=True):
        return SystemRec(system=system, claimed_by=ship, depth=int(system != H), reached=reached, bought=reached)

    return ExploreState(
        probes=["P1"], handover=False, keep_scouting=False, to_map=[H],
        systems={H: claim(H, "P1"), A: claim(A, "P2", False), B: claim(B, "P5", False)},
        fleet={"P1": rec("P1", H, Step.ARRIVED, "order", ordering=1),
               "P2": rec("P2", H, Step.TRAVELLING, "trip", target=A),
               "P3": rec("P3", H, Step.SCOUTING, "leg"),
               "P5": rec("P5", H, Step.TRAVELLING, "gone", target=B)})


def seeded(store):
    for child in CHILDREN:
        if store.get(child.actor_id) is None:
            store.save(child.model_copy(deep=True))
    return sql_cache(store)


def assert_healed(final) -> None:
    assert final.status is Status.DONE, final.last_error
    assert set(final.fleet) >= {"P1", "P2", "P3", "P4", "P5"} and final.spent >= 20_000
    assert all(p.step is Step.SETTLED and p.child is None and not p.ordering for p in final.fleet.values())
    assert final.systems[A].reached and {H, A, B} <= set(final.systems)


async def test_lost_children_are_applied_and_the_bought_probe_joins():
    async with running(stuck_world()) as (supervisor, _):
        seeded(supervisor.store)
        explorer = stuck()
        supervisor.add(explorer)
        final = await supervisor.wait(explorer.actor_id)
    assert_healed(final)
    assert any(p.startswith("P5: travelling outcome lost") for p in final.problems)


async def test_a_bought_probe_another_actor_holds_is_taken_once_it_is_free():
    async with running(stuck_world()) as (supervisor, _):
        seeded(supervisor.store)
        supervisor.leases.lease("someone", None, {ship_lease("P4")})
        explorer = stuck()
        supervisor.add(explorer)
        await until(lambda: supervisor.get(explorer.actor_id).fleet["P2"].child != "trip")
        live = supervisor.get(explorer.actor_id)
        assert "P4" not in live.fleet and live.fleet["P1"].child == "order" and live.status is Status.RUNNING
        supervisor.leases.release("someone")
        final = await supervisor.wait(explorer.actor_id)
    assert_healed(final)


def small_stuck() -> ExploreState:
    """The lost order and leg alone: no probe left to fly, so the end does not depend on timing."""
    s = stuck()
    s.systems = {H: s.systems[H]}
    s.fleet = {p: s.fleet[p] for p in ("P1", "P3")}
    s.max_systems = 1
    return s


async def test_healing_is_crash_safe():
    # where the parallel scouting legs leave the probes depends on their timing: not compared
    report = await assert_crash_safe(stuck_world, small_stuck, cache=seeded,
                                     compare=lambda snapshot: {k: v for k, v in snapshot.items() if k != "ships"})
    assert report.reference_calls > 0
