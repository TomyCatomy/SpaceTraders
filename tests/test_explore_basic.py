"""Explore: probes buy more probes on arrival, claim systems one by one, and go on through the gates."""
from support.contract_plan import ship_info
from support.explore import A, B, C, H, U, add_probe, chain, explore, fan, gate, running, until

from actors.explore import ExploreState, Step
from actors.members import MembersControl
from runtime.leases import ship_lease
from runtime.state import Status


def state(**kwargs) -> ExploreState:
    return ExploreState(**{"probes": ["P1"], "handover": False, "keep_scouting": False, **kwargs})


def new_probes(server) -> list[str]:
    return sorted(s.symbol for s in server.ships.values() if s.symbol.startswith("TESTER"))


def jumps_into(server, system: str) -> list[tuple]:
    return [j for j in server.jumps if j[2] == gate(system)]


async def test_a_probe_buys_one_per_unclaimed_neighbour_and_each_goes_to_its_own_system():
    server = fan()
    final, _ = await explore(server, state())
    assert final.status is Status.DONE, final.last_error
    assert set(final.systems) == {H, A, B, C}  # U's gate is under construction: never claimed
    assert new_probes(server) == ["TESTER-2", "TESTER-3", "TESTER-4"] and final.bought == 3
    ships = [ship for ship, _, _ in server.jumps]
    assert sorted(ships) == new_probes(server)  # one jump each, to three different gates
    assert sorted(dest for _, _, dest in server.jumps) == [gate(A), gate(B), gate(C)]
    assert {rec.claimed_by for rec in final.systems.values()} >= {"P1", *new_probes(server)}
    assert not jumps_into(server, U)


async def test_a_system_without_a_yard_is_served_from_the_nearest_one_through_the_gates():
    server = chain()
    final, _ = await explore(server, state())
    assert final.status is Status.DONE, final.last_error
    assert set(final.systems) == {H, A, B, C}
    # Every probe was bought at H (the only yard); the ones for B and C flew on through A's gate.
    assert final.bought == 3 and [p for p in server.ships if p.startswith("TESTER")] == new_probes(server)
    assert sorted(set(j[2] for j in server.jumps)) == [gate(A), gate(B), gate(C)]
    assert [(j[1], j[2]) for j in server.jumps if j[0] == "TESTER-4"] == [
        (gate(H), gate(A)), (gate(A), gate(B)), (gate(B), gate(C))]
    assert server.credits == 2_000_000 - 3 * 20_000 - 6 * 5_000  # three probes and six jumps, nothing else


async def test_max_depth_and_max_systems_limit_the_claims():
    final, _ = await explore(chain(), state(max_depth=1))
    assert set(final.systems) == {H, A}
    final, _ = await explore(fan(), state(max_systems=2))
    assert len(final.systems) == 2


async def test_a_probe_added_while_exploring_is_read_and_used_and_one_taken_out_is_let_go():
    server = chain()
    add_probe(server, "P2", gate(A))
    fleet = {p: ship_info(p) for p in ("P1", "P2")}
    async with running(server) as (supervisor, _):
        control = MembersControl(supervisor, lambda: fleet)
        explorer = state()
        supervisor.add(explorer)
        await until(lambda: supervisor.get(explorer.actor_id).fleet)
        await control.add(explorer.actor_id, "probe", ["P2"])
        assert supervisor.leases.holders(ship_lease("P2")) == [explorer.actor_id]
        final = await supervisor.wait(explorer.actor_id)
        assert final.status is Status.DONE, final.last_error
        assert "P2" in final.fleet and final.fleet["P2"].step is not Step.LOST
    async with running(chain()) as (supervisor, _):
        control = MembersControl(supervisor, lambda: fleet)
        explorer = state()
        supervisor.add(explorer)
        await until(lambda: supervisor.get(explorer.actor_id).fleet)
        removal = await control.remove(explorer.actor_id, ships=["P1"])
        assert removal.removed == ["P1"] and supervisor.leases.holders(ship_lease("P1")) == []
        final = await supervisor.wait(explorer.actor_id)
        assert final.fleet["P1"].step is Step.LOST and final.fleet["P1"].removed and final.status is Status.DONE
