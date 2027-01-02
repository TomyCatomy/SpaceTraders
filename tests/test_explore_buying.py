"""Explore buys each probe where it is cheapest, in small orders, never at a yard it has not priced: the first probe
of a system reads its shipyard before anything else and buys there what the system needs."""
from types import SimpleNamespace

from support.explore import A, B, H, add_probe, fan, gate, market, running, sql_cache, world
from test_probe_source import NothingCached, Prices, settled, star

from actors.explore import Explore, ExploreState, ScoutLegState, Step
from actors.explore.flight import buyer_flight
from actors.explore.purchases import assign
from actors.explore.source import destinations, plan
from actors.explore.yards import sources
from harness.crash import assert_crash_safe
from runtime.clock import FakeClock


def test_demand_spreads_as_each_purchase_raises_a_yards_price():
    state, reader = star(), NothingCached()
    state.price_step, state.max_probes = 0.1, 10
    found = plan(state, reader, [H] * 6, {H: 30_000, A: 28_000})  # from A: 5,000 more for the jump
    assert (len(found[H][0]), len(found[A][0])) == (3, 3)  # H: 30,000 33,000 36,300; A: 33,000 35,800 38,880


async def test_an_order_is_capped_and_what_does_not_fit_stays_wanted():
    state, reader = star(), Prices(**{H: 20_000})
    state.max_probes, state.balance = 2, False
    state.gates[H].links = {f"X1-N{n}": f"X1-N{n}-G" for n in range(5)}
    state.gates.update({s: state.gates[B].model_copy() for s in state.gates[H].links})
    buyer = settled(state, "P1", H)
    await assign(state, SimpleNamespace(supervisor=None), reader, {})
    assert buyer.supply == 2 and len(buyer.supply_for) == 2 and len(destinations(state, {})) == 3


class Unread(Prices):
    def shipyards_selling(self, ship_type, system=None):
        return [f"{system}-M"]


def test_a_yard_with_no_known_price_is_no_source():
    state = star()
    settled(state, "P1", H)
    settled(state, "P2", A)
    assert sources(state, Unread(**{H: 20_000})) == {H: 20_000}


def needing(server):
    """A's markets trade among themselves, so it needs several probes."""
    for n, kind in ((2, "EXPORT"), (3, "IMPORT"), (4, "IMPORT")):
        server.add_good(f"{market(A)}{n}", "COPPER", type=kind, price=10 * n)
    server.add_good(f"{market(A)}2", "COPPER", price=10)
    return server


async def test_a_new_system_s_probe_reads_the_shipyard_first_and_buys_there_before_anything_else():
    server = needing(world({H: [A], A: [H]}, yards={A: 20_000}, markets={A: 4}))
    async with running(server) as (supervisor, _):
        explore = ExploreState(probes=["P1"], handover=False, keep_scouting=False, reread_age=1,
                               goods_reads_per_minute=0)  # listings are read without a ship, before it arrives
        supervisor.add(explore)
        final = await supervisor.wait(explore.actor_id)
    assert final.bought >= 1, final.problems
    of_a = [call for call in server.calls if call.startswith(f"GET /systems/{A}/waypoints/{market(A)}")
            or call == "POST /my/ships"]
    yard_read = f"GET /systems/{A}/waypoints/{market(A)}/shipyard"
    others = [i for i, call in enumerate(of_a) if call.endswith("/market")]
    assert of_a.index(yard_read) < of_a.index("POST /my/ships") < min(others, default=len(of_a))


def price_world():
    server = fan(yards={H: 20_000})
    add_probe(server, "P2", gate(H))
    return server


async def test_the_price_leg_is_crash_safe():
    report = await assert_crash_safe(price_world, lambda: ScoutLegState(ship="P2", system=H, yards=[market(H)]),
                                     cache=sql_cache)
    assert report.reference_calls > 0


async def test_after_a_load_or_a_failed_step_explore_decides_again_at_once():
    clock, state = FakeClock(), ExploreState()
    await Explore.reconcile(state, SimpleNamespace(clock=clock))
    assert state.busy_until == clock.now()


async def test_a_probe_reading_the_price_is_left_to_it():
    state = star()
    state.balance = False
    probe = settled(state, "P1", H, Step.SCOUTING)
    probe.pricing = True
    await assign(state, SimpleNamespace(supervisor=None), Prices(**{H: 20_000}), {})
    assert probe.supply == 0


class Placed(Prices):
    """H and A each have a shipyard at (900, 0) from the gate; ships are at the waypoint `at` names."""

    def __init__(self, at=None, **prices):
        super().__init__(**prices)
        self.at = at or {}

    def waypoints(self, system):
        spots = [(f"{system}-M", 900), (f"{system}-G", 0)]
        return SimpleNamespace(value=[SimpleNamespace(symbol=s, x=x, y=0, traits=[]) for s, x in spots])

    def ship(self, ship):
        where = self.at.get(ship)
        return None if where is None else SimpleNamespace(value=SimpleNamespace(nav=SimpleNamespace(
            waypointSymbol=where)))


def test_the_buying_probe_s_flight_to_its_yard_counts():
    state = star()
    settled(state, "P1", H)
    reader = Placed(at={"P1": f"{H}-G"}, **{H: 20_000, A: 30_000})
    assert buyer_flight(state, reader, H) == 2515 and buyer_flight(state, reader, A) == 0
    yards = {H: 20_000, A: 10_000}  # from A: a jump, and 2,515 s from its yard to its gate
    assert list(plan(state, reader, [H], yards)) == [H] and list(plan(state, reader, [H], yards, {H: 2515})) == [A]


async def test_a_probe_on_an_order_elsewhere_is_not_waited_for_where_buying_here_is_cheaper():
    state = star()
    state.balance = False
    other = settled(state, "P2", A, Step.ARRIVED)
    other.supply, other.ordering, other.supply_for = 2, 2, [H, A]
    buyer = settled(state, "P1", H)
    ctx = SimpleNamespace(supervisor=None)
    await assign(state, ctx, Prices(**{H: 50_000, A: 20_000}), {})  # dearer here than there plus the jump
    assert buyer.supply == 0 and other.supply_for == [H, A]
    await assign(state, ctx, Prices(**{H: 22_000, A: 20_000}), {})
    assert (buyer.supply, buyer.supply_for, buyer.supply_cap) == (1, [H], 25_000) and other.supply_for == ["", A]
