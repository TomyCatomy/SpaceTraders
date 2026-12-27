"""Leftover cargo: the trip ends with what it realised, the rest is a lot of its own, every row counted once."""
from datetime import UTC, datetime

from support.explore import market
from support.haul import FREIGHTER, SECOND, A, M, controller, finished, haul_hq, ticking, two_buyers

from scripts.common.api import LedgerEntry
from scripts.common.haul.carry import close_sold, lot_rows, split, split_remainder
from scripts.common.haul.record import Haul, State
from scripts.common.haul.trip import Actual, Deal

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def row(kind: str, good: str, units: int, amount: int) -> LedgerEntry:
    return LedgerEntry(at=NOW, kind=kind, amount=amount, ship="F1", good=good, units=units, waypoint=None,
                       actor_id=None, actor_kind=None)


def merged() -> State:
    """A trip as an earlier version saved it: most sold, 14 units of DRIVES aboard, merged with later goods."""
    traded = Actual(bought={"DRIVES": Deal(units=86, money=3_141_408), "FOOD": Deal(units=10, money=1_000)},
                    sold={"DRIVES": Deal(units=72, money=3_079_242), "FOOD": Deal(units=10, money=1_500)})
    trip = Haul(ship="F1", buy="X1-A-B", sell="X1-A-S", goods=["DRIVES", "FOOD"], expected=9, requests=9,
                actual=3_079_242 + 1_500 - 3_141_408 - 1_000, started_at=NOW, finished_at=NOW,
                paid={"DRIVES": 36_528, "FOOD": 100}, refused=["X1-A-S"], traded=traded)
    return State(started_at=NOW, open={"F1": trip})


def total(state: State) -> int:
    return sum(h.actual for h in [*state.hauls, *state.carried.values(), *state.open.values()])


def test_the_trip_ends_with_what_it_realised_and_the_lot_carries_its_cost():
    state = merged()
    before = total(state)

    split_remainder(state, "F1", {"DRIVES": 14}, NOW)

    trip, lot, kept = state.hauls[0], state.carried["F1 DRIVES"], state.open["F1"]
    assert total(state) == before and lot.actual == -511_392 and trip.actual == before + 511_392
    assert trip.traded.bought["DRIVES"].units == 72 and lot.traded.bought["DRIVES"] == Deal(units=14, money=511_392)
    assert kept.paid == {"DRIVES": 36_528} and kept.refused == ["X1-A-S"] and not kept.actual
    split(state, "F1", {"DRIVES": 14}, NOW)  # once only
    assert len(state.hauls) == 1 and total(state) == before


def test_a_good_not_yet_sold_anywhere_is_not_leftover():
    state = merged()
    split_remainder(state, "F1", {"DRIVES": 14, "GOLD": 5}, NOW)  # GOLD may be for a further stop
    assert not state.hauls and not state.carried


def test_the_lots_sales_are_its_own_and_count_once():
    state = merged()
    split_remainder(state, "F1", {"DRIVES": 14}, NOW)
    before = total(state)

    rows = [row("SELL", "DRIVES", 4, 100_000), row("JUMP", "ANTIMATTER", 1, -5_000)]
    assert lot_rows(state, "F1", ["DRIVES"], rows, 6) == ([], 0)
    close_sold(state, "F1", {"DRIVES": 10}, NOW)
    assert len(state.hauls) == 1 and total(state) == before + 95_000  # not performance until all is sold

    rows = [row("SELL", "DRIVES", 10, 300_000), row("SELL", "FOOD", 1, 7)]
    assert lot_rows(state, "F1", ["FOOD", "DRIVES"], rows, 6) == ([rows[1]], 6)
    close_sold(state, "F1", {}, NOW)
    done = state.hauls[1]
    assert done.leftover and done.actual == -511_392 + 395_000 and done.traded.sold["DRIVES"].units == 14
    assert not state.carried and not state.open


async def test_a_leftover_survives_a_restart_and_is_sold_later(tmp_path):
    found = two_buyers()
    found.waypoints[M].goods["IRON"].sell_step = 399  # one transaction, then under the floor
    found.waypoints[SECOND].goods["IRON"].sell = found.waypoints[market(A)].goods["IRON"].sell = 1
    async with haul_hq(found) as hq:
        first = controller(hq, found, tmp_path)
        await ticking(first, lambda: first.state.carried and not first.state.legs)
        ledger = sum(e.amount for e in await hq.ledger())
        assert len(first.state.hauls) == 1 and total(first.state) == ledger
        assert first.state.hauls[0].actual > 0 and first.state.carried[f"{FREIGHTER} IRON"].actual < 0

        second = controller(hq, found, tmp_path)
        found.waypoints[SECOND].goods["IRON"].sell = 400
        found.waypoints[SECOND].goods["IRON"].sell_step = 0
        actor, refused = await hq.start_leg({"kind": "fetch_market", "system": "X1-H", "waypoint": SECOND})
        assert refused is None, refused
        await finished(hq, actor)
        second.state.avoid.clear()
        await ticking(second, lambda: not second.state.carried and not second.state.legs)
        ledger = sum(e.amount for e in await hq.ledger())

    assert [h.leftover for h in second.state.hauls[:2]] == [False, True] and total(second.state) == ledger
    assert second.state.avoid == {}  # selling a lot is a sale like any other: not a failed order
