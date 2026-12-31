"""Buying freighters: paced over the hour, in parallel only far apart, only while they are the investment."""
from datetime import timedelta

from support.growth import CFG, NOW, Hq, freighter_fleet, group, look, progress, ship

from scripts.expand import ExpandConfig
from scripts.expand.budget import fund_body
from scripts.expand.growth import buy_freighters, keep_yard_prices, note_order
from scripts.expand.growth.pace import quota
from scripts.expand.hq import EndedOrder
from scripts.expand.markets.look import haulers

FAR = {"X1-H": ["X1-B"], "X1-B": ["X1-H", "X1-C"], "X1-C": ["X1-B", "X1-D"], "X1-D": ["X1-C", "X1-A"],
       "X1-A": ["X1-D"]}


def _near() -> Hq:
    return Hq(profits={"X1-H": 100_000, "X1-A": 200_000})


def test_three_an_hour_or_five_percent_of_the_fleet():
    assert quota(0, CFG) == 3 and quota(60, CFG) == 3 and quota(100, CFG) == 5


async def test_it_orders_for_the_best_system_and_the_next_only_after_twenty_minutes():
    state = progress()
    order = (await buy_freighters(_near(), look(), state, CFG))[0]
    assert (order.command.count, order.command.deliver_to) == (1, "X1-A-BUY") and state.freighter_fund > 4_000_000
    note_order(state, NOW)
    state.attempts["freighter"] = NOW

    hq = _near()
    hq.groups = [group(units=1, kind="SHIP_PURCHASE", good=CFG.freighter_type)]
    early = await buy_freighters(hq, look(at=NOW + timedelta(minutes=10)), state, CFG)
    assert [a.command for a in early] == [None]
    later = await buy_freighters(hq, look(ship("F0", system="X1-A"), at=NOW + timedelta(minutes=21)), state, CFG)
    assert later[0].command.deliver_to == "X1-H-BUY"


async def test_no_more_than_the_hours_number():
    state = progress()
    for minutes in (0, 20, 40):
        state.growth.planned = ["X1-A"]
        note_order(state, NOW + timedelta(minutes=minutes))
    hq = _near()
    hq.groups = [group(units=3, kind="SHIP_PURCHASE", good=CFG.freighter_type)]
    waiting = await buy_freighters(hq, look(at=NOW + timedelta(minutes=59)), state, CFG)
    assert waiting[0].command is None and "hour" in waiting[0].text


async def test_systems_four_jumps_apart_are_bought_for_at_once():
    state = progress()
    state.systems |= {name: {"depth": 1} for name in ("X1-B", "X1-C", "X1-D")}
    hq = Hq(profits={"X1-H": 100_000, "X1-A": 200_000}, gates=FAR)
    order = (await buy_freighters(hq, look(), state, CFG))[0].command
    assert order.count == 2 and [t["params"]["waypoint"] for t in order.then] == ["X1-A-BUY", "X1-H-BUY"]


async def test_an_order_that_bought_nothing_is_forgotten():
    state = progress()
    state.growth.planned = ["X1-A"]
    note_order(state, NOW)
    assert (await buy_freighters(_near(), look(at=NOW + timedelta(minutes=15)), state, CFG))[0].command
    assert state.growth.orders == []


async def test_an_ended_order_that_bought_nothing_frees_the_pace_and_the_savings_and_says_why_once():
    state = progress(freighter_fund=15_000_000)
    state.growth.planned = ["X1-A"]
    note_order(state, NOW, "order-1")
    state.attempts["freighter"] = NOW
    hq = _near()
    hq.finished_orders = [EndedOrder(actor_id="order-1", status="DONE",
                                     skipped={CFG.freighter_type: "not sold in X1-H"})]
    said = await buy_freighters(hq, look(at=NOW + timedelta(seconds=30)), state, CFG)
    assert [(a.key, a.command) for a in said] == [("freighter:empty", None)] and "not sold in X1-H" in said[0].text
    assert state.growth.orders == [] and state.freighter_fund <= 4_200_000


async def test_the_way_from_the_seller_is_what_a_freighter_costs():
    state, hq = progress(), Hq(profits={"X1-A": 200_000}, gates={"X1-H": ["X1-A"], "X1-A": ["X1-H", "X1-B"],
                                                                 "X1-B": ["X1-A"]})
    state.systems |= {"X1-B": {"depth": 2}}
    hq.sellers = {"X1-B-Y": 4_000_000}
    order = (await buy_freighters(hq, look(*freighter_fleet(3)), state, CFG))[0]
    assert order.command.max_jumps == 1_000 and state.growth.candidates[0].yard_jumps == 1
    assert "4,005,000" in order.text


async def test_exploring_or_halted_buys_no_freighter_and_saves_nothing():
    for mode in ("explore", "halt"):
        state = progress(freighter_fund=4_000_000)
        state.growth.mode = mode
        assert await buy_freighters(_near(), look(), state, CFG) == [] and state.freighter_fund == 0


async def test_one_that_would_not_pay_back_is_not_ordered():
    state = progress(reset_at=NOW + timedelta(hours=2))
    waiting = await buy_freighters(_near(), look(), state, CFG)
    assert "pay back" in waiting[0].text
    state = progress()
    assert "saving" in (await buy_freighters(Hq(room=1_000), look(), state, CFG))[0].text


async def test_yards_with_our_ship_are_read_again():
    state, hq = progress(), Hq()
    hq.yards = {"X1-H": {"X1-H-M": [CFG.freighter_type], "X1-H-Y": [CFG.freighter_type], "X1-H-Z": ["SHIP_PROBE"]}}
    actions = await keep_yard_prices(hq, look(ship("P", cargo=0)), state, CFG)
    assert [a.key for a in actions] == ["yard:X1-H-M"]
    assert await keep_yard_prices(hq, look(at=NOW + timedelta(minutes=5)), state, CFG) == []


def test_the_pools_get_no_ship_hauling_takes_and_old_switches_load():
    fleet = look(ship("SHUTTLE", 40), *freighter_fleet(1), ship("COMMAND", 40, role="COMMAND"))
    old = ExpandConfig.from_dict({"trade": False, "haul": False, "freighters": 0, "haul_config": {"enabled": False}})
    assert old.haul_settings().enabled and [s.symbol for s in haulers(fleet, old)] == ["SHUTTLE"]


def test_jumps_do_not_draw_on_the_freighter_savings_unless_jumps_are_saved_for_too():
    assert [r["kind"] for r in fund_body(0, CFG, 4_000_000)["routes"]] == ["SHIP"]
    both = fund_body(10_000, CFG, 4_000_000)
    assert [r["kind"] for r in both["routes"]] == ["SHIP", "SHIP", "JUMP"] and both["target"] == 4_010_000
