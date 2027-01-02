"""A new freighter is delivered away from its seller only where more than two are within two jumps of it already."""
from support.growth import CFG, Hq, freighter_fleet, hauls, look, progress, ship, station_trip

from scripts.common.haul.record import Running, State
from scripts.common.progress import save_record
from scripts.expand import ExpandConfig
from scripts.expand.growth import buy_freighters

LINE = ["X1-H", "X1-B", "X1-C", "X1-D", "X1-A"]
GATES = {s: LINE[max(0, i - 1):i] + LINE[i + 1:i + 2] for i, s in enumerate(LINE)}
YARD = "X1-H-Y"


def _hq(**fields) -> Hq:
    hq = Hq(profits={"X1-H": 100_000, "X1-A": 200_000}, gates=GATES)
    hq.sellers = {YARD: 4_000_000, "X1-A-Y": 4_500_000}
    for name, value in fields.items():
        setattr(hq, name, value)
    return hq


def _progress():
    state = progress()
    state.systems |= {name: {"depth": 1} for name in ("X1-B", "X1-C", "X1-D")}
    return state


async def _order(*ships, hq=None, cfg=CFG, haul=None, state=None):
    state = state or _progress()
    return (await buy_freighters(hq or _hq(), look(*ships), state, cfg, haul))[0], state


def _delivered(action) -> bool:
    return action.command.deliver_to is not None or action.command.then is not None


async def test_two_near_the_seller_leave_the_new_one_there_and_three_send_it_away():
    said, state = await _order(ship("F0"), ship("F1", system="X1-C"))
    assert not _delivered(said) and said.command.count == 1
    assert said.command.max_jumps == 1_000 and said.command.max_price == CFG.freighter_max_price
    assert state.growth.planned == ["X1-H"] and "4,000,000" in said.text and state.freighter_fund > 0
    said, _ = await _order(*freighter_fleet(3))
    assert said.command.deliver_to == "X1-A-BUY"


async def test_freighters_more_than_two_jumps_off_do_not_count():
    far = [ship(f"F{i}", system="X1-D") for i in range(5)]
    said, _ = await _order(*far)
    assert not _delivered(said)


async def test_where_one_is_heading_counts_not_where_it_is(tmp_path):
    near, off = freighter_fleet(3), [ship(f"G{i}", system="X1-D") for i in range(3)]
    away = _hq(observed=[station_trip("F0", "X1-A-BUY")])
    assert not _delivered((await _order(*near, hq=away))[0])
    coming = _hq(observed=[station_trip(s.symbol, "X1-B-BUY") for s in off])
    assert _delivered((await _order(*off, hq=coming))[0])
    path = hauls(tmp_path / "haul.json")
    leg = Running(actor_id="a", side="buy", buy="X1-A-BUY", sell="X1-H-SELL", goods=["G"], expected=0, requests=1,
                  started_at=look().now)
    save_record(State(started_at=look().now, legs={"F0": leg}), path)
    assert not _delivered((await _order(*near, haul=path))[0])


async def test_ones_chosen_earlier_count_so_a_batch_splits_where_the_kind_changes():
    cfg = ExpandConfig(spread_count=0)
    said, state = await _order(cfg=cfg)
    assert not _delivered(said) and said.command.count == 1 and state.growth.planned == ["X1-H"]


async def test_a_batch_that_is_delivered_keeps_one_delivery_per_ship():
    hq = _hq()
    hq.sellers = {"X1-C-Y": 4_000_000}
    said, _ = await _order(*[ship(f"F{i}", system="X1-C") for i in range(3)], hq=hq)
    assert [t["params"]["waypoint"] for t in said.command.then] == ["X1-A-BUY", "X1-H-BUY"]


async def test_the_numbers_are_settings():
    near = freighter_fleet(3)
    assert not _delivered((await _order(*near, cfg=ExpandConfig(spread_count=3)))[0])
    there = [ship(f"F{i}", system="X1-C") for i in range(3)]
    assert not _delivered((await _order(*there, cfg=ExpandConfig(spread_jumps=1)))[0])


async def test_one_left_at_the_seller_is_judged_without_the_way_there():
    hq = _hq(room=4_000_000)
    hq.sellers = {"X1-C-Y": 4_000_000}
    said, _ = await _order(hq=hq)
    assert said.command is not None and "4,000,000" in said.text
