"""Kinds: the live params exist on the states, ships by role become the job's params, scout and contract start."""
import pytest
from support.buy_ships import A1, world
from support.dispatcher import wait_for
from support.hq import running_hq

from actors.build_gate import BuildGateState
from actors.contract_plan import ContractPlanState
from actors.explore import ExploreState
from actors.extraction import ExtractionState
from actors.operations import OPERATION_KINDS, Slot, job_params
from actors.operations.params import live_fields
from actors.scout import ScoutProbeState
from actors.supply_market import SupplyPlanState
from actors.trade import TradeState
from runtime.state.members import AllocationError

STATES = {"trade": TradeState, "scout": ScoutProbeState, "gate": BuildGateState, "explore": ExploreState,
          "supply_market": SupplyPlanState,
          "contract": ContractPlanState, "extraction": ExtractionState}


@pytest.mark.parametrize("kind", sorted(STATES))
def test_every_live_param_is_a_field_of_the_state_that_reads_it(kind):
    live = live_fields(OPERATION_KINDS[kind].params)
    assert live and live <= set(STATES[kind].model_fields)


def test_kinds_without_live_params_declare_none():
    assert [k for k, info in OPERATION_KINDS.items() if info.params and not live_fields(info.params)] == [
        "survey", "station"]


def test_ships_by_role_become_the_params_of_the_job():
    slots = {"command": [Slot("C")], "buyer": [Slot("B1"), Slot("B2")]}
    assert job_params("contract", {"buyers": ["B0"]}, slots) == ("C", {
        "buyers": ["B0", "B1", "B2"]})
    assert job_params("supply_market", {"market": "M"}, slots) == ("C", {"market": "M", "buyers": ["B1", "B2"]})
    assert job_params("gate", {"burn": False}, {"buyer": [Slot("B1"), Slot("B2")]}) == (
        "B1", {"burn": False, "buyers": ["B2"]})
    assert job_params("explore", {}, {"probe": [Slot("P1"), Slot("P2")]}) == ("P1", {"probes": ["P2"]})
    assert job_params("station", {"waypoint": A1}, {"ship": [Slot("S")]}) == ("S", {"waypoint": A1})


def test_extraction_sites_get_their_ships_from_the_roles():
    sites = [{"waypoint": "W1", "mode": "MINE", "sale": "here"}, {"waypoint": "W2"}]
    slots = {"extractor": [Slot("D1", "W1"), Slot("D2", "W1"), Slot("D3", "W3", "SIPHON")],
             "surveyor": [Slot("S1", "W1")], "transport": [Slot("H1")]}
    lead, params = job_params("extraction", {"sites": sites, "burn": True}, slots)
    assert lead == "D1" and params["transports"] == ["H1"] and params["burn"] is True
    assert params["sites"] == [{"waypoint": "W1", "mode": "MINE", "sale": "here", "extractors": ["D1", "D2"],
                                "surveyor": "S1"}, {"waypoint": "W3", "mode": "SIPHON", "extractors": ["D3"]}]
    with pytest.raises(AllocationError, match="needs a `site`"):
        job_params("extraction", {"sites": sites}, {"extractor": [Slot("D1")]})  # two sites, none named
    with pytest.raises(AllocationError, match="needs an extractor"):
        job_params("extraction", {"sites": sites}, {"transport": [Slot("H1")]})


async def test_scout_is_a_pool_of_probes_once_the_waypoints_are_cached():
    async with running_hq(world()) as hq:
        body = {"kind": "scout", "ships": {"probe": ["SHIP-2"]}}
        data = (await hq.http.post("/operations", json=body)).json()
        assert data["code"] == "no_market_data" and data["error_kind"] == "conflict"
        fix = data["fix"] and None
        started = await hq.http.post("/actors", json={"kind": "fetch_waypoints", "system": "X1-TEST"})
        assert started.status_code == 201, started.text
        await wait_for(lambda: hq.cache.reader.waypoints("X1-TEST") is not None)
        response = await hq.http.post("/operations", json={**body, "params": {"refresh": 120}})
        assert response.status_code == 201, response.text
        view = response.json()
        pool = hq.supervisor.get(view["id"])
        assert view["kind"] == "scout" and pool.kind == "multi_ship" and pool.ships == ["SHIP-2"]
        assert pool.template.balanced and pool.template.refresh.total_seconds() == 120 and fix is None
        assert [(m["ship"], m["role"]) for m in view["ships"]] == [("SHIP-2", "probe")]
        probe = (await hq.http.patch(f"/operations/{view['id']}", json={"params": {"refresh": 30}}))
        assert probe.status_code == 200 and hq.supervisor.get(view["id"]).template.refresh.total_seconds() == 30


async def test_a_contract_takes_its_buyers_by_role():
    server = world()
    server.add_ship("SHIP-3", A1)
    async with running_hq(server) as hq:
        body = {"kind": "contract", "ships": {"command": ["SHIP-1"], "buyer": ["SHIP-3"]},
                "params": {"max_unit_price": 900}}
        view = (await hq.http.post("/operations", json=body)).json()
        plan = hq.supervisor.get(view["id"])
        assert view["kind"] == "contract" and plan.kind == "contract_plan" and plan.max_unit_price == 900
        assert plan.ship == "SHIP-1" and plan.buyers == ["SHIP-3"]
