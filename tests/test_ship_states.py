"""`ship_state`: idle, working, incoming, held, and lent / backing off / being replaced, derived on read."""
from datetime import UTC, datetime, timedelta

from support.allocation import allocation_world, quiet, start_pool
from support.dispatcher import A, policy

import actors.stay  # noqa: F401  (registers the stay job)
from actors.dispatcher import DispatcherPolicy, DispatcherState
from actors.dispatcher.policy import Handover, Loan, Replacement
from actors.dispatcher.ship_states import Holder, ship_state
from actors.jobs import ShipInfo
from runtime.control import HoldShips, RemoveShips
from runtime.state import HandActor, Handed, HandHold, HandJob

NOW = datetime(2026, 1, 1, tzinfo=UTC)
INFO = ShipInfo(symbol="S1", role="HAULER", frame="FRAME_LIGHT_FREIGHTER", system="X1-T", waypoint="X1-T-A",
                nav_status="DOCKED")
STAY_A = {"job": "stay", "params": {"waypoint": A}}


def state_of(symbol: str = "S1", holder: Holder | None = None, **fields) -> dict:
    d = DispatcherState(ships={"S1": INFO}, **fields)
    return ship_state(d, symbol, holder, NOW)


def handover(then, handed: Handed) -> Handover:
    return Handover(buyer="buy-1", ship="S1", info=INFO, then=then, handed=handed)


def test_a_ship_nobody_has_is_idle():
    s = state_of()
    assert s["state"] == "idle" and s["operation_id"] is None and s["eligible_at"] is None and not s["lent"]


def test_a_ship_with_a_lease_holder_is_working_with_its_role():
    s = state_of(holder=Holder("op-1", "extraction", "extractor", "X1-T-B"))
    assert (s["state"], s["operation_id"], s["operation_kind"], s["role"], s["site"]) == (
        "working", "op-1", "extraction", "extractor", "X1-T-B")
    assert s["home_operation_id"] is None


def test_a_held_ship_is_held_and_says_why():
    assert state_of(held=["S1"])["held_reason"] == "operator"
    assert state_of(held=["S1"], last_outcome={"S1": "stay CANCELLED: cancelled"})["held_reason"] == "stopped"
    reserved = state_of(policy=DispatcherPolicy(reserved=["S1"]))
    assert reserved["state"] == "held" and reserved["held_reason"] == "reserved"


def test_a_working_ship_that_is_also_held_is_working():
    assert state_of(holder=Holder("op-1"), held=["S1"])["state"] == "working"


def test_a_ship_being_handed_over_is_incoming_not_held_although_the_record_holds_it():
    pooled = handover(HandActor(actor="pool-1"), Handed(to="pool", actor_id="pool-1"))
    s = state_of(holder=Holder("buy-1"), handovers={"S1": pooled}, held=["S1"])
    assert s["state"] == "incoming" and s["operation_id"] == "pool-1" and s["incoming"]["to"] == "pool"
    assert s["incoming"]["buyer"] == "buy-1"
    sited = handover(HandActor(actor="x-1", role="extractor", site="X1-T-B"), Handed(to="extraction", actor_id="x-1"))
    s = state_of(handovers={"S1": sited})
    assert (s["role"], s["site"], s["operation_id"]) == ("extractor", "X1-T-B", "x-1")
    job = handover(HandJob(job="stay"), Handed(to="job", job="stay"))
    s = state_of(handovers={"S1": job})
    assert s["state"] == "incoming" and s["operation_id"] is None and s["incoming"]["job"] == "stay"


def test_a_handover_that_will_end_held_says_why():
    failed = handover(HandActor(actor="gone"), Handed(to="held", reason="no actor gone"))
    s = state_of(handovers={"S1": failed})
    assert s["state"] == "incoming" and s["incoming"] == {"buyer": "buy-1", "to": "held", "job": None,
                                                          "reason": "no actor gone"}
    assert state_of(handovers={"S1": handover(HandHold(hold=True), Handed(to="held"))})["state"] == "incoming"


def test_a_lent_ship_works_for_the_borrower_and_knows_its_home():
    loan = {"S1": Loan(pool="pool-1", borrower="plan-1")}
    s = state_of(holder=Holder("plan-1", "contract", "buyer"), loans=loan)
    assert (s["state"], s["operation_id"], s["role"], s["home_operation_id"], s["lent"]) == (
        "working", "plan-1", "buyer", "pool-1", True)
    early = state_of(loans=loan, held=["S1"])  # the borrower has not leased it yet
    assert (early["state"], early["operation_id"], early["role"], early["home_operation_id"]) == (
        "working", "plan-1", "borrowed", "pool-1")


def test_an_idle_ship_backing_off_shows_when_it_is_eligible_again():
    later = NOW + timedelta(minutes=2)
    s = state_of(retry_after={"S1": later}, job_failures={"S1": 2}, last_outcome={"S1": "trade FAILED: boom"})
    assert s["state"] == "idle" and s["eligible_at"] == later.isoformat() and s["job_failures"] == 2
    assert s["last_outcome"] == "trade FAILED: boom"
    assert state_of(retry_after={"S1": NOW - timedelta(minutes=1)})["eligible_at"] is None  # over


def test_a_ship_being_replaced_is_working_then_held_and_says_so():
    record = {"S1": Replacement(cancel="old-1", job="station", params={})}
    working = state_of(holder=Holder("old-1"), replacements=record, held=["S1"])
    assert working["state"] == "working" and working["replacement"] == {"cancelling": "old-1", "job": "station"}
    held = state_of(replacements=record, held=["S1"])
    assert held["state"] == "held" and held["replacement"]["job"] == "station"
    assert "replacing old-1" in held["held_reason"]


async def test_the_dispatcher_derives_states_from_its_scan_and_the_lease_table():
    async with allocation_world(policy(STAY_A), ships=3) as (supervisor, dispatcher):
        assert {s["symbol"]: s["state"] for s in dispatcher.fleet_ships()} == {
            "SHIP-1": "working", "SHIP-2": "working", "SHIP-3": "working"}
        stays = [s for s in supervisor.running() if s.kind == "stay"]
        one = dispatcher.fleet_ship("SHIP-1")
        assert one["operation_kind"] == "station" and one["operation_id"] in {s.actor_id for s in stays}
        assert one["role"] == "ship" and one["location"]["waypoint"] == A and one["actions"] == []
        assert dispatcher.fleet_ship("NOPE") is None


async def test_pool_members_are_working_for_the_pool_and_released_ones_idle_or_held():
    async with allocation_world(policy(), ships=3) as (supervisor, dispatcher):
        pool_id = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"])
        await dispatcher.execute(HoldShips(ships=["SHIP-3"]))
        await quiet(supervisor, dispatcher)
        ships = {s["symbol"]: s for s in dispatcher.fleet_ships()}
        assert [ships[s]["state"] for s in ("SHIP-1", "SHIP-2", "SHIP-3")] == ["working", "working", "held"]
        assert ships["SHIP-1"]["operation_id"] == pool_id and ships["SHIP-1"]["role"] == "ship"
        assert [s["symbol"] for s in dispatcher.fleet_ships(operation=pool_id)] == ["SHIP-1", "SHIP-2"]
        assert [s["symbol"] for s in dispatcher.fleet_ships(state="held")] == ["SHIP-3"]
        assert dispatcher.fleet_ships(system="X1-NOPE") == []
        assert ships["SHIP-3"]["actions"][0]["path"] == "/fleet/ships/release"
        await dispatcher.execute(HoldShips(ships=["SHIP-3"]))  # idempotent
        removed = await dispatcher.execute(RemoveShips(actor_id=pool_id, ships=["SHIP-2"], hold=False))
        assert removed.ok, removed.error
        await quiet(supervisor, dispatcher)
        assert dispatcher.fleet_ship("SHIP-2")["state"] == "idle"
        assert dispatcher.fleet_ship("SHIP-2")["actions"][0]["path"] == "/fleet/ships/hold"
