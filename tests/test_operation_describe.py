"""Operation records (actors/operations): kinds, status mapping, members, backfill, history. Pure, no server."""
from datetime import UTC, datetime, timedelta

from actors.build_gate.state import BuildGateState
from actors.contract_plan.state import ContractPlanState
from actors.dispatcher import DispatcherState
from actors.explore.state import ExploreState, ProbeRec
from actors.extraction.site import SiteSpec
from actors.extraction.state import ExtractionState
from actors.multi_ship import MultiShipState
from actors.operations import OperationStatus, Origin, adopt, members_of, note, operation_kind, params_of, status_of
from actors.operations.sync import is_operation
from actors.scout import ScoutMarketsState
from actors.stay import StayPhase, StayState
from actors.survey.state import SurveyState
from actors.trade import TradeState
from actors.travel import TravelState
from runtime.state import BaseState, Status, state_from_dict

T0 = datetime(2026, 12, 15, 12, tzinfo=UTC)


def pool_of(ships: list[str], template: BaseState | None = None) -> MultiShipState:
    return MultiShipState(template=template or TradeState(ship=""), ships=ships)


def test_every_top_level_kind_gets_an_operation_kind():
    site = SiteSpec(waypoint="X1-T-A", mode="MINE", extractors=["E1"])
    cases = [
        (TradeState(ship="S1"), "trade"), (pool_of(["S1"]), "trade"),
        (ScoutMarketsState(system="X1-T", ships=["P"]), "scout"),
        (ExtractionState(sites=[site]), "extraction"), (ContractPlanState(ship="S1"), "contract"),
        (BuildGateState(ship="S1"), "gate"), (ExploreState(probes=["P1"]), "explore"),
        (SurveyState(ship="S1"), "survey"),
        (StayState(ship="S1", at="X1-T-A"), "station"), (TravelState(ship="S1", dest="X1-T-B"), "travel"),
    ]
    assert [operation_kind(state) for state, _ in cases] == [kind for _, kind in cases]
    records: dict = {}
    adopt(records, [state for state, _ in cases], T0, {})
    assert sorted(r.kind for r in records.values()) == sorted(kind for _, kind in cases)
    assert {r.kind for r in records.values() if r.internal} == {"travel"}


def test_status_mapping():
    state = TradeState(ship="S1")
    assert status_of(state) is OperationStatus.STARTING  # no step committed yet
    state.progress_at = T0
    assert status_of(state) is OperationStatus.RUNNING
    state.paused = True
    assert status_of(state) is OperationStatus.PAUSED
    for done, expected in [(Status.DONE, "done"), (Status.FAILED, "failed"), (Status.CANCELLED, "stopped")]:
        assert status_of(state.model_copy(update={"status": done})).value == expected
    parked = StayState(ship="S1", at="X1-T-A", phase=StayPhase.STAY, progress_at=T0)
    assert status_of(parked) is OperationStatus.WAITING  # parked by design, not stalled


def test_a_pool_whose_ships_all_wait_out_of_work_is_waiting():
    pool = pool_of(["S1", "S2"])
    pool.progress_at = T0
    pool.reruns = {"S1": T0}
    assert status_of(pool) is OperationStatus.RUNNING
    pool.reruns["S2"] = T0
    assert status_of(pool) is OperationStatus.WAITING


def test_members_by_role():
    site = SiteSpec(waypoint="X1-T-A", mode="MINE", extractors=["E1", "E2"], store="ST", surveyor="SU")
    extraction = ExtractionState(sites=[site], transports=["H1"], borrowed=["H1"])
    assert {(m.ship, m.role, m.site, m.lent) for m in members_of(extraction)} == {
        ("E1", "extractor", "X1-T-A", False), ("E2", "extractor", "X1-T-A", False), ("ST", "store", "X1-T-A", False),
        ("SU", "surveyor", "X1-T-A", False), ("H1", "transport", None, True)}
    contract = ContractPlanState(ship="C1", buyers=["B1"], miners=["M1"], haulers=["H1"], borrowed=["B1"])
    assert [(m.ship, m.role, m.lent) for m in members_of(contract)] == [
        ("C1", "command", False), ("B1", "buyer", True), ("M1", "miner", False), ("H1", "hauler", False)]
    gate = BuildGateState(ship="G1", buyers=["G2"])
    assert [(m.ship, m.role) for m in members_of(gate)] == [("G1", "buyer"), ("G2", "buyer")]
    explore = ExploreState(probes=["P1"], fleet={"P2": ProbeRec(ship="P2", system="X1-T", role="stay")})
    assert [(m.ship, m.role) for m in members_of(explore)] == [("P1", "probe"), ("P2", "probe")]
    assert [(m.ship, m.role) for m in members_of(pool_of(["S1", "S2"]))] == [("S1", "ship"), ("S2", "ship")]
    assert [m.ship for m in members_of(TravelState(ship="S9", dest="X1-T-B"))] == ["S9"]  # from its ship lease


def test_a_record_is_made_once_and_follows_the_lifecycle():
    records: dict = {}
    state = TradeState(ship="S1")
    note(records, state, T0, origin=Origin(by="rule"))
    record = records[state.actor_id]
    assert (record.id, record.kind, record.status, record.started_at) == (state.actor_id, "trade", "running", T0)
    assert record.origin.by == "rule" and record.title == "Trade (S1)" and record.history[0].event == "started"
    state.paused = True
    note(records, state, T0 + timedelta(minutes=1))  # no origin given: it stays
    state.paused = False
    note(records, state, T0 + timedelta(minutes=2))
    state.status = Status.FAILED
    state.last_error = "no route"
    note(records, state, T0 + timedelta(minutes=3))
    record = records[state.actor_id]
    assert len(records) == 1 and record.origin.by == "rule"
    note(records, state, T0, origin=Origin(by="purchase"), job="stay")  # the dispatcher's word corrects a record
    corrected = records[state.actor_id]
    assert corrected.origin.by == "purchase" and corrected.kind == "station" and not corrected.internal
    assert [(h.event, h.status.value) for h in record.history] == [
        ("started", "running"), ("paused", "paused"), ("resumed", "running"), ("finished", "failed")]
    assert record.finished and record.finished_at == T0 + timedelta(minutes=3)
    assert record.outcome.status is OperationStatus.FAILED and record.outcome.reason == "no route"


def test_backfill_is_idempotent_and_skips_the_dispatcher_and_spawned_actors():
    running, done = TradeState(ship="S1"), TravelState(ship="S2", dest="X1-T-B", status=Status.DONE)
    child = TravelState(ship="S3", dest="X1-T-B", parent_id=running.actor_id)
    states = [running, done, child, DispatcherState()]
    assert [is_operation(s) for s in states] == [True, True, False, False]
    records: dict = {}
    saved = {done.actor_id: T0 - timedelta(hours=1)}
    adopt(records, states, T0, saved)
    assert set(records) == {running.actor_id, done.actor_id}
    before = {k: v.model_dump() for k, v in records.items()}
    adopt(records, states, T0 + timedelta(hours=5), saved)
    assert {k: v.model_dump() for k, v in records.items()} == before
    old = records[done.actor_id]
    assert old.status is OperationStatus.DONE and old.internal and old.kind == "travel"
    assert old.started_at is None and old.finished_at == saved[done.actor_id]
    assert [(h.event, h.at) for h in old.history] == [("adopted", None), ("finished", saved[done.actor_id])]
    assert records[running.actor_id].origin.by == "operator" and records[running.actor_id].history[0].event == "adopted"


def test_an_old_stored_dispatcher_state_loads_without_operations():
    raw = DispatcherState().model_dump(mode="json")
    del raw["operations"]
    assert state_from_dict(raw).operations == {}
    record = note(state := {}, TradeState(ship="S1"), T0) and state
    full = DispatcherState(operations=record).model_dump(mode="json")
    assert state_from_dict(full).operations == record


def test_the_params_of_a_pool_are_its_templates():
    pool = pool_of(["S1"], TradeState(ship="", credit_reserve=500))
    assert params_of(pool)["credit_reserve"] == 500


def test_old_finished_records_are_dropped_and_a_copy_of_the_state_shares_them():
    from actors.operations.record import KEEP_FINISHED, KEEP_FINISHED_INTERNAL
    records: dict = {}
    for n in range(KEEP_FINISHED_INTERNAL + 5):
        done = TravelState(ship="S1", dest="X1-T-B", status=Status.DONE)
        note(records, done, T0, at=T0 + timedelta(minutes=n))
    assert len(records) == KEEP_FINISHED_INTERNAL  # the oldest went
    running = [TradeState(ship=f"S{n}") for n in range(3)]
    for state in running:
        note(records, state, T0)
    assert sum(not r.finished for r in records.values()) == 3 and KEEP_FINISHED > KEEP_FINISHED_INTERNAL
    state = DispatcherState(operations=records)
    copy = state.model_copy(deep=True)
    assert copy.operations == records and all(copy.operations[i] is records[i] for i in records)
