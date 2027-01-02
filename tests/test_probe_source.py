"""A probe is bought where it is cheapest to import from, whatever the price, and a short sale blocks only that yard."""
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from support.explore import A, B, C, H

from actors.buy_ships import BuyShipsState
from actors.explore import ExploreState, GateRec, ProbeRec, Step, SystemRec
from actors.explore.absorb import _ordered
from actors.explore.decide import decide
from actors.explore.moves import send
from actors.explore.source import destinations, import_cost, plan
from runtime.cache.views import ShipPrice
from runtime.state import Status


class NothingCached:
    def waypoints(self, system):
        return None

    def good_rows(self):
        return []

    def waypoints_with_trait(self, system, trait):
        return []

    def markets(self, system):
        return []

    def ship_prices(self, ship_type, system=None):
        return []


def star() -> ExploreState:
    state = ExploreState()
    state.systems = {s: SystemRec(system=s, claimed_by="P1", depth=0, reached=True, mapped=True) for s in (H, A)}
    state.gates = {H: GateRec(gate=f"{H}-G", built=True, links={A: f"{A}-G", B: f"{B}-G"}),
                   A: GateRec(gate=f"{A}-G", built=True, links={H: f"{H}-G"}),
                   B: GateRec(gate=f"{B}-G", built=True)}
    return state


def test_the_jumps_and_the_time_on_the_way_count():
    state, reader = star(), NothingCached()
    assert import_cost(state, reader, H, 30_000, H) == 30_000
    assert import_cost(state, reader, H, 30_000, B) == 35_000
    assert import_cost(state, reader, A, 30_000, B) == 40_000 + 30 * 600  # one cooldown between the two jumps
    assert import_cost(state, reader, B, 30_000, H) is None


def test_the_cheapest_source_wins_and_pays_up_to_the_next_one():
    state, reader = star(), NothingCached()
    assert plan(state, reader, [H, H], {H: 90_000, A: 20_000}) == {A: ([H, H], 90_000 - 5_000)}
    assert plan(state, reader, [H], {H: 90_000, A: 88_000}) == {H: ([H], 93_000)}
    assert plan(state, reader, [B], {H: 90_000}) == {H: ([B], None)}


class Prices(NothingCached):
    """Cached probe prices by system; records the jump pairs asked for."""

    def __init__(self, **prices):
        self.asking, self.pairs = prices, []

    def ship_prices(self, ship_type, system=None):
        return [ShipPrice(f"{s}-M", s, ship_type, p, None, None, None) for s, p in self.asking.items()
                if system in (None, s)]

    def jump_cooldown(self, origin, dest):
        self.pairs.append((origin, dest))


def settled(state: ExploreState, ship: str, system: str, step: Step = Step.SETTLED) -> ProbeRec:
    state.fleet[ship] = ProbeRec(ship=ship, system=system, role="stay", step=step)
    return state.fleet[ship]


def test_the_cooldown_is_asked_for_the_jump_made():
    state, reader = star(), Prices()
    import_cost(state, reader, A, 30_000, B)
    assert reader.pairs == [(A, H)]


def test_a_bought_probe_goes_where_it_was_chosen_for_and_is_not_bought_again():
    state = star()
    state.gates[C] = GateRec(gate=f"{C}-G", built=True, markets=9)
    state.gates[H].links[C] = f"{C}-G"
    probe = settled(state, "P2", H, Step.READY)
    probe.role, probe.dest = "onward", B
    assert destinations(state, {}) == [C]
    assert send(state, probe)[0].dest == f"{B}-G" and probe.dest is None  # not C, with its many markets


async def test_an_arrival_order_at_a_cheap_yard_goes_before_an_import():
    state = star()
    state.balance, state.handover = False, False
    state.systems[A].bought = False
    settled(state, "P1", H)
    settled(state, "P2", A, Step.ARRIVED)
    ctx = SimpleNamespace(clock=SimpleNamespace(now=lambda: datetime.now(UTC)), supervisor=None)
    orders = [c for c in await decide(state, ctx, Prices(**{H: 50_000, A: 20_000})) if isinstance(c, BuyShipsState)]
    assert [(o.system, o.order) for o in orders] == [(A, {"SHIP_PROBE": 1})]


@pytest.mark.parametrize("price, blocked", [(50_000, False), (20_000, True)])
def test_a_yard_whose_price_rose_over_the_cap_is_not_blocked(price, blocked):
    state = star()
    buyer = settled(state, "P1", H, Step.ARRIVED)
    buyer.supply, buyer.supply_cap = 1, 30_000
    order = BuyShipsState(order={"SHIP_PROBE": 1}, status=Status.DONE)
    cache = SimpleNamespace(reader=Prices(**{H: price}))
    ctx = SimpleNamespace(clock=SimpleNamespace(now=lambda: datetime.now(UTC)), cache=cache)
    _ordered(state, ctx, buyer, order)
    assert (H in state.supply_blocked) is blocked
