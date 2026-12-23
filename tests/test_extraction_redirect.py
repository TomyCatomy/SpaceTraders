"""A transport waiting at a site with nothing to take goes to a site whose store has cargo waiting."""
from types import SimpleNamespace

import pytest
from support.extraction import AST, GAS, LATER, T0, extraction, gas_site, mine_site, seeded_cache, world

from actors.extraction import ExtractionState, SiteRole, SiteStandState
from actors.extraction.diversion import Diversion
from actors.extraction.redirect import send_over
from actors.multi_step import StandPhase
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore


def away() -> FakeServer:
    """The miner brings nothing for a long while (its asteroid yields almost only ice, which is jettisoned: like a
    miner on a long drift flight); the mine's store already has a little ore."""
    server = world(transport_hold=8)  # small holds and a half-full miner keep the run (and its replays) short
    server.ships["ST2"].cargo_capacity = 8
    server.ships["M1"].cargo = {"IRON_ORE": 4}
    server.add_asteroid(AST, 30, 40, ["ICE_WATER"] * 20 + ["IRON_ORE"])
    server.ships["ST1"].cargo = {"IRON_ORE": 2}
    return server


def state() -> ExtractionState:
    s = extraction([mine_site(), gas_site()], max_trips=1, burn=False)
    s.rates = {"M1": [[1000.0, 1.0]]}  # the mine looks about to fill: the transport goes there first
    return s


async def test_the_transport_goes_to_the_full_store_keeping_its_cargo():
    server = away()
    final, _ = await run_actor(server, StateStore.in_memory(), state(), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    trip = final.trips[0]
    assert trip["site"] == GAS and trip["sold"]["IRON_ORE"] >= 2  # loaded at the mine first, then moved over
    assert {"HYDROCARBON", "LIQUID_HYDROGEN"} & set(trip["sold"]) and sum(trip["sold"].values()) == 8
    assert "/my/ships/T1/navigate" in " ".join(server.calls) and not any("4271" in c for c in server.calls)
    assert final.heading.get("T1") in (None, GAS)


async def test_redirecting_survives_a_crash_anywhere():
    def compare(snapshot: dict) -> dict:  # which gas is aboard when depends on how the parallel legs interleave
        return {ship: snapshot["cargo"][ship] for ship in ("ST1", "T1")}  # the mine's ore moved over and was sold

    await assert_crash_safe(away, state, cache=seeded_cache, compare=compare, extra_actors=1)


class Leg:
    finished = False

    def __init__(self, node: SiteStandState):
        self.node = node

    def active_path(self) -> list[SiteStandState]:
        return [self.node]


class Legs:
    """A supervisor stub: the stand-by of each ship's leg, and the changes applied."""

    def __init__(self, *nodes: SiteStandState):
        self.nodes = {n.ship: Leg(n) for n in nodes}
        self.changed: list[str] = []

    def get(self, ship: str) -> Leg:
        return self.nodes[ship]

    async def update(self, ship: str, change) -> None:
        self.changed.append(ship)


def waiting(ship: str, at: str, role: SiteRole, capacity: int, units: int) -> SiteStandState:
    return SiteStandState(ship=ship, at=at, role=role, cargo_capacity=capacity, cargo={"HYDROCARBON": units},
                          ready=True, phase=StandPhase.WAIT)


@pytest.mark.parametrize("stored, sent", [(0, []), (10, []), (20, ["T1"]), (30, ["T1"]), (40, ["T1", "T2"])])
async def test_only_as_many_transports_go_as_the_waiting_cargo_calls_for(stored: int, sent: list[str]):
    s = extraction([mine_site(), gas_site()], transports=("T1", "T2"))
    s.heading, s.legs = {"T1": AST, "T2": AST}, {ship: ship for ship in ("T1", "T2", "ST2")}
    legs = Legs(waiting("T1", AST, SiteRole.TAKE, 20, 0), waiting("T2", AST, SiteRole.TAKE, 20, 1),
                waiting("ST2", GAS, SiteRole.STORE, 100, stored))
    for _ in range(3):
        await send_over(SimpleNamespace(supervisor=legs), s)
    assert legs.changed == sent and [t for t, at in s.heading.items() if at == GAS] == sent


@pytest.mark.parametrize("stored, sent", [(39, []), (40, ["T1"])])
async def test_a_blocked_site_gets_the_transport_waiting_elsewhere_for_a_diverted_good(stored: int, sent: list[str]):
    held = Diversion(holder="P", contract_id="C1", good="COPPER_ORE", units=20, until=T0 + LATER,
                     reserved={"T1": 20})
    s = extraction([mine_site(), gas_site()], diversions=[held])
    s.heading, s.legs = {"T1": AST}, {ship: ship for ship in ("T1", "ST2")}
    legs = Legs(waiting("T1", AST, SiteRole.TAKE, 20, 1), waiting("ST2", GAS, SiteRole.STORE, 40, stored))
    for _ in range(2):
        await send_over(SimpleNamespace(supervisor=legs), s)
    assert legs.changed == sent
