"""Rules 1 and 3: exploring's hourly allowance as its `max_spend`, and another dropped once rules 1 and 2 are done."""
from datetime import timedelta
from types import SimpleNamespace

from support.growth import CFG, NOW, Hq, look, progress

from scripts.common.api import BudgetState
from scripts.expand.growth import drop_explore
from scripts.expand.growth.explore_budget import probe_cap
from scripts.expand.growth.verdict import EXPLORE, HALT


def _state(**growth):
    state = progress()
    state.growth.shuttle_wanted = False
    for name, value in growth.items():
        setattr(state.growth, name, value)
    return state


async def test_exploring_may_spend_what_the_explore_budget_has_left_and_halted_nothing():
    state, hq = _state(), Hq()
    seen = look()
    seen.view = SimpleNamespace(spent=70_000)
    assert await probe_cap(hq, seen, state, CFG) == 170_000
    body = hq.budgets_set["explore"]
    assert (body["target"], body["refill_seconds"]) == (100_000, 3600)
    hq.balances["explore"] = BudgetState(name="explore", balance=16_000, drop=50_000)
    assert await probe_cap(hq, seen, state, CFG) == 136_000
    state.growth.mode = HALT
    assert await probe_cap(hq, seen, state, CFG) == 70_000


async def _explore(hq, state):
    await probe_cap(hq, look(), state, CFG)


async def test_the_second_allowance_is_dropped_once_an_hour_and_only_up_to_one_unspent():
    state, hq = _state(), Hq()
    await _explore(hq, state)
    assert len(await drop_explore(hq, look(), state, CFG)) == 1 and hq.drops[0][:2] == ("explore", 100_000)
    assert await drop_explore(hq, look(at=NOW + timedelta(minutes=59)), state, CFG) == []
    later = look(at=NOW + timedelta(minutes=60))
    assert await drop_explore(hq, later, state, CFG) == []  # the last is unspent: nothing piles up
    hq.balances["explore"] = hq.balances["explore"].model_copy(update={"drop": 16_000})
    await drop_explore(hq, later, state, CFG)
    assert hq.drops[-1][:2] == ("explore", 84_000)


async def test_rule_two_and_the_money_come_first_and_halt_drops_nothing():
    for state, hq in [(_state(shuttle_wanted=True), Hq()), (_state(shuttle_wanted=None), Hq()),
                      (_state(mode=HALT), Hq()), (_state(), Hq(room=199_999))]:
        await _explore(hq, state)
        assert await drop_explore(hq, look(), state, CFG) == [] and hq.drops == []
    state, hq = _state(mode=EXPLORE), Hq(room=200_000)
    await _explore(hq, state)
    assert await drop_explore(hq, look(), state, CFG)
