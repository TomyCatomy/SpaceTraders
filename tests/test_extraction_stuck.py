"""Self-selling modes (here, auto, best) are refused at a site its extractors can leave but not return to."""
import pytest
from support.far_site import A1, SYSTEM, far_seeded, far_world

from actors.extraction import ExtractionControl, ExtractionState, SiteAccess, SiteSpec
from actors.extraction.modes import ModeUnavailable
from actors.jobs import ShipInfo
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.store import StateStore
from runtime.supervisor import Supervisor

NEAR = "X1-TEST-NEAR"


def _fleet(server) -> dict[str, ShipInfo]:
    return {s: ShipInfo(symbol=s, system=SYSTEM, waypoint=A1, nav_status="DOCKED", role=ship.role, frame=ship.frame,
                        cargo_capacity=ship.cargo_capacity, fuel=ship.fuel, fuel_capacity=ship.fuel_capacity)
            for s, ship in server.ships.items()}


@pytest.mark.parametrize("sale", ["best", "here", "auto"])
async def test_a_self_selling_sale_at_a_one_way_drift_site_is_refused_with_the_transport_fix(monkeypatch, sale):
    server = far_world()
    server.add_asteroid(NEAR, 30, 0, ["IRON_ORE"])
    store = StateStore.in_memory()
    supervisor = Supervisor(StepContext(make_api(server.transport()), server.clock, cache=far_seeded(store)), store)
    control = ExtractionControl(supervisor, lambda: _fleet(server))
    state = ExtractionState(sites=[SiteSpec(waypoint=NEAR, extractors=["M1"], store="ST1")], transports=["T1"],
                            time_value=0.1, burn=False, system=SYSTEM)
    supervisor.add(state)
    monkeypatch.setattr("actors.extraction.reach.site_access",
                        lambda *a: SiteAccess(ship="M1", how="DRIFT", reachable=True))
    with pytest.raises(ModeUnavailable) as raised:
        await control.set_site(state.actor_id, NEAR, sale=sale)
    error = raised.value
    assert error.code == "mode_unavailable" and "M1" in error.args[0]
    assert [(f.method, f.path, f.body) for f in error.fix[:1]] == [
        ("PATCH", f"/operations/{state.actor_id}/sites/{NEAR}", {"sale": "transport"})]
    assert error.fix[1].body["role"] == "store"
    assert supervisor.get(state.actor_id).site_of(NEAR).sale == "transport"  # nothing changed
    await control.set_site(state.actor_id, NEAR, sale="transport")  # the way out is allowed
    await supervisor.cancel(state.actor_id)
