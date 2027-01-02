"""Exploring's top-up from leftover earnings while no freighter seller is known, or in the explore mode."""
from datetime import timedelta
from types import SimpleNamespace

from support.growth import CFG, NOW, Hq, group, look, progress

from scripts.common.api import BudgetState
from scripts.expand.growth import drop_explore, top_up
from scripts.expand.growth.explore_budget import probe_cap
from scripts.expand.growth.verdict import BUY, EXPLORE, HALT

HOUR = timedelta(hours=1)


def _hq(traded: int = 500_000, **fields) -> Hq:
    hq = Hq(price=None, **fields)
    hq.traded = traded
    return hq


async def _tick(hq, state, at=NOW, credits=90_000_000, cfg=CFG, saved=None):
    """A tick's cap and top-up; returns the actions."""
    await probe_cap(hq, look(at=at), state, cfg)
    return await top_up(hq, look(at=at, credits=credits), state, cfg,
                        lambda: None if saved is None else saved.append(state.growth.topup_at))


async def test_what_was_earned_less_fuel_jumps_and_ships_is_dropped_and_may_be_spent_at_once():
    hq, state, saved = _hq(), progress(), []
    hq.groups = [group(-20_000, kind="PURCHASE", good="FUEL"), group(-900_000, kind="PURCHASE", good="IRON"),
                 group(-100_000, kind="SHIP_PURCHASE", good="SHIP_PROBE"), group(-30_000, kind="JUMP", good=None)]
    hq.contracts = [SimpleNamespace(status="done", actual=50_000, finished_at=NOW - timedelta(minutes=5))]
    (action,) = await _tick(hq, state, saved=saved)
    assert "400,000" in action.text and hq.drops == [("explore", 400_000, f"extra:{NOW.isoformat()}")]
    assert state.growth.probe_cap == 500_000 and saved == [NOW]  # saved before the drop


async def test_each_earning_counts_once_also_after_a_restart():
    hq, state = _hq(), progress()
    await _tick(hq, state)
    restarted = state.model_validate_json(state.model_dump_json())
    assert await _tick(hq, restarted, NOW + timedelta(minutes=59)) == []
    await _tick(hq, restarted, NOW + HOUR)
    assert hq.trade_windows == [NOW - HOUR, NOW]  # the second window starts where the first ended
    await _tick(hq, restarted, NOW + 5 * HOUR)
    assert hq.trade_windows[-1] == NOW + 4 * HOUR  # and never reaches back further than a period


async def test_what_exploring_spent_of_the_top_up_is_not_charged_again():
    hq, state = _hq(), progress()
    await _tick(hq, state)
    hq.balances["explore"] = hq.balances["explore"].model_copy(update={"drop": 200_000})  # 300,000 spent
    hq.groups = [group(-300_000, kind="SHIP_PURCHASE", good="SHIP_PROBE")]
    await _tick(hq, state, NOW + HOUR)
    assert hq.drops[-1][1] == 500_000 and state.growth.extra == 700_000


async def test_only_cash_no_budget_needs_and_nothing_at_a_loss_or_halted():
    hq, state = _hq(), progress()
    hq.balances["fuel"] = BudgetState(name="fuel", target=100_000)
    hq.balances["trading"] = BudgetState(name="trading", target=800_000, held=100_000)
    hq.balances["expansion"] = BudgetState(name="expansion", target=90_000_000)
    await _tick(hq, state, credits=1_000_000)
    assert hq.drops[-1][1] == 100_000  # 1,000,000 less fuel, trading's cash and exploring's allowance
    for traded, mode in [(-50_000, "buy"), (500_000, HALT)]:
        hq, state = _hq(traded), progress()
        state.growth.mode = mode
        assert await _tick(hq, state) == [] and hq.drops == []


async def test_a_known_seller_means_no_top_up_and_takes_the_unspent_one_back():
    hq, state = _hq(), progress()
    state.growth.shuttle_wanted = False
    await _tick(hq, state)
    assert await drop_explore(hq, look(), state, CFG)  # rule 3's money is beside the top-up
    assert hq.balances["explore"].drop == 600_000
    hq.yards = {"X1-H": {"X1-H-Y": [CFG.freighter_type]}}
    (action,) = await _tick(hq, state, NOW + timedelta(minutes=1))
    assert "500,000" in action.text and hq.removed == ["explore"]
    assert hq.balances["explore"].drop == 100_000 and state.growth.probe_cap == 200_000
    assert await _tick(hq, state, NOW + 2 * HOUR) == [] and len(hq.drops) == 3


async def test_a_priced_or_surveyed_seller_and_the_setting_turn_it_off():
    priced, listed = Hq(), _hq()
    priced.traded = 500_000
    state = progress()
    state.systems["X1-A"].shipyards = [CFG.freighter_type]
    state.systems["X1-A"].reached = True
    assert await _tick(priced, progress()) == [] and await _tick(listed, state) == []
    off = CFG.from_dict({"explore_topup": False})
    assert await _tick(_hq(), progress(), cfg=off) == []


async def test_the_explore_mode_tops_up_with_a_seller_known_and_buying_again_takes_the_unspent_back():
    hq, state = _hq(), progress()
    hq.yards = {"X1-H": {"X1-H-Y": [CFG.freighter_type]}}
    assert await _tick(hq, state) == [] and hq.drops == []  # buying
    state.growth.mode = EXPLORE
    (action,) = await _tick(hq, state)
    assert "500,000" in action.text and state.growth.probe_cap == 600_000  # usable at once
    hq.balances["explore"] = hq.balances["explore"].model_copy(update={"drop": 200_000})  # 300,000 spent
    state.growth.mode = HALT
    assert await _tick(hq, state, NOW + timedelta(minutes=1)) == [] and len(hq.drops) == 1  # nothing extra
    assert await probe_cap(hq, look(), state, CFG) == 0  # nor may any of it be spent
    state.growth.mode = BUY
    (action,) = await _tick(hq, state, NOW + timedelta(minutes=2))
    assert "200,000" in action.text and hq.balances["explore"].drop == 0 and state.growth.extra == 0
    assert state.growth.probe_cap == 100_000  # the hourly allowance alone
    state.growth.mode = EXPLORE
    assert await _tick(hq, state, NOW + timedelta(minutes=3)) == []  # one a period, however the mode flips
    hq.groups = [group(-300_000, kind="SHIP_PURCHASE", good="SHIP_PROBE")]
    await _tick(hq, state, NOW + HOUR)
    assert hq.drops[-1][1] == 500_000 and state.growth.extra == 500_000  # the spent top-up is not charged again


async def test_back_to_buying_with_no_seller_known_keeps_the_top_up_and_the_setting_stops_it_exploring_too():
    hq, state = _hq(), progress()
    state.growth.mode = EXPLORE
    await _tick(hq, state)
    state.growth.mode = BUY
    assert await _tick(hq, state, NOW + timedelta(minutes=1)) == [] and state.growth.extra == 500_000
    off, quiet = CFG.from_dict({"explore_topup": False}), progress()
    quiet.growth.mode = EXPLORE
    assert await _tick(_hq(), quiet, cfg=off) == []
