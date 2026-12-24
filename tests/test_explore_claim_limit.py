"""An exploration lowered to what it has claimed buys no further probes and sends none on."""
from types import SimpleNamespace

from actors.explore.buying import order_for
from actors.explore.graph import frontier
from actors.explore.moves import send
from actors.explore.purchases import assign
from actors.explore.state import ExploreState, GateRec, ProbeRec, Step, SystemRec
from runtime.cache.views import ShipPrice

CTX = SimpleNamespace(supervisor=None)


class NoPrices:
    def ship_prices(self, ship_type, system=None):
        return []

    def waypoints(self, system):
        return None


class Priced(NoPrices):
    def ship_prices(self, ship_type, system=None):
        return [ShipPrice("H-M", "H", ship_type, 20_000, None, None, None)] if system in (None, "H") else []


async def test_at_the_claim_limit_nothing_is_bought_or_claimed():
    probe = ProbeRec(ship="P1", system="H", role="onward", step=Step.SETTLED)
    state = ExploreState(probes=["P1"], fleet={"P1": probe}, max_systems=1, credits=1_000_000,
                         systems={"H": SystemRec(system="H", claimed_by="P1", depth=0, reached=True, mapped=True)},
                         gates={"H": GateRec(gate="H-G", built=True, links={"A": "A-G"}),
                                "A": GateRec(gate="A-G", built=True)})
    await assign(state, CTX, NoPrices(), {})
    assert frontier(state) == [] and order_for(state, probe) is None
    assert send(state, probe) == [] and probe.step is Step.SETTLED and list(state.systems) == ["H"]
    state.max_systems = 2
    await assign(state, CTX, Priced(), {})
    assert frontier(state) == ["A"] and order_for(state, probe).order == {"SHIP_PROBE": 1}
