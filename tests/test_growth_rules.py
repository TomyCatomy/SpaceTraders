"""The investment mode: stop all ship investment, explore instead, or buy freighters; and the measures behind it."""
from datetime import timedelta

from support.growth import CFG, NOW, Hq, freighter_fleet, hauls, look, progress

from scripts.expand.claims import paused
from scripts.expand.growth import watch
from scripts.expand.growth.metrics import add_sample, per_ship_hour, ship_hours
from scripts.expand.growth.verdict import BUY, EXPLORE, HALT, Metrics, verdict


def _metrics(**fields) -> Metrics:
    return Metrics(**{"freighters": 10, "idle": 0, "wait": 1.0, "rate": 100.0, "peak": 100.0, "full": True,
                      "repays": True, **fields})


def test_a_drop_of_forty_percent_of_the_best_window_switches_to_exploring_and_back():
    assert verdict(_metrics(rate=61.0), CFG)[0] == BUY
    assert verdict(_metrics(rate=60.0), CFG)[0] == EXPLORE
    assert verdict(_metrics(rate=75.0), CFG)[0] == BUY  # recovered
    assert verdict(_metrics(rate=10.0, full=False), CFG)[0] == BUY  # no check before four hours


def test_idle_freighters_slow_requests_and_no_payback_stop_all_ship_investment():
    assert verdict(_metrics(idle=1), CFG)[0] == BUY
    assert verdict(_metrics(idle=2), CFG)[0] == HALT
    assert verdict(_metrics(freighters=0, idle=0), CFG)[0] == BUY
    assert verdict(_metrics(wait=120.0), CFG)[0] == BUY
    assert verdict(_metrics(wait=121.0), CFG)[0] == HALT
    assert verdict(_metrics(repays=False, rate=10.0), CFG)[0] == HALT  # over exploring
    assert verdict(_metrics(repays=None), CFG)[0] == BUY


def test_ship_hours_skip_the_time_the_script_did_not_run():
    samples = []
    assert add_sample(samples, NOW, 2, 3600) == 0
    assert add_sample(samples, NOW + timedelta(seconds=300), 2, 3600) == 300
    assert add_sample(samples, NOW + timedelta(seconds=2000), 2, 3600) == 600  # a gap counts up to 10 min
    assert ship_hours(samples, NOW, NOW + timedelta(seconds=2000)) == 2 * 900 / 3600
    assert per_ship_hour(samples, [], 3600, NOW + timedelta(seconds=2000)) is None


async def _run(state, hq, path, hours: float, fleet, busy: bool = True, profit: int = 1_000_000, start: int = 0):
    """A tick each 5 minutes; every freighter finishes a haul an hour."""
    actions = []
    for tick in range(start, start + int(hours * 12) + 1):
        now = NOW + timedelta(minutes=5 * tick)
        if tick % 12 == 0:
            hauls(path, *((s.symbol, -5 * t, profit) for t in range(0, tick + 1, 12) for s in fleet))
        leased = [s.symbol for s in fleet] if busy else []
        actions += await watch(hq, look(*fleet, at=now, leased=leased), state, CFG, path)
    return actions


async def test_the_peak_is_kept_and_a_fall_from_it_is_told_apart_across_a_restart(tmp_path):
    path, hq, state = tmp_path / "haul.json", Hq(), progress()
    fleet = freighter_fleet(2)
    await _run(state, hq, path, 5, fleet)
    g = state.growth
    assert g.mode == BUY and g.peak and g.covered >= CFG.profit_window

    state = type(state).model_validate_json(state.model_dump_json())  # restarted
    path.write_text(path.read_text().replace('"actual": 1000000', '"actual": 100000'))
    actions = [a for a in await watch(hq, look(*fleet, at=NOW + timedelta(hours=5, minutes=5),
                                               leased=["F0", "F1"]), state, CFG, path)]
    assert state.growth.mode == EXPLORE and "investing: explore" in actions[0].text
    assert state.growth.peak == g.peak


async def test_an_idle_fifth_halts_and_clears_again_and_the_claims_pause(tmp_path):
    path, hq, state = tmp_path / "haul.json", Hq(), progress()
    state.claim_check.claim = True  # trading has dropped: only the halt holds claims
    fleet = freighter_fleet(5)
    await _run(state, hq, path, 0.5, fleet)
    assert state.growth.mode == BUY  # seen for the first time: busy
    await watch(hq, look(*fleet, at=NOW + timedelta(minutes=65), leased=[f"F{i}" for i in range(1, 5)]),
                state, CFG, path)
    assert state.growth.mode == BUY  # a gap in watching: every ship counts as busy again
    for minute in range(70, 110, 5):
        await watch(hq, look(*fleet, at=NOW + timedelta(minutes=minute), leased=[f"F{i}" for i in range(1, 5)]),
                    state, CFG, path)
    assert state.growth.mode == HALT and "1 of 5" in state.growth.reason
    assert "no ship investment" in paused(look(), state, CFG)
    await watch(hq, look(*fleet, at=NOW + timedelta(minutes=115), leased=[s.symbol for s in fleet]), state, CFG, path)
    assert state.growth.mode == BUY and paused(look(), state, CFG) is None


async def test_slow_freighter_requests_halt(tmp_path):
    hq, state = Hq(), progress()
    hq.waits = {"sequence": 200.0, "explore": 1.0}
    await watch(hq, look(*freighter_fleet(1)), state, CFG, tmp_path / "haul.json")
    assert state.growth.mode == HALT and state.growth.probe_cap == 0


async def test_a_freighter_that_cannot_pay_back_before_the_reset_halts(tmp_path):
    path, hq = tmp_path / "haul.json", Hq()
    state = progress(reset_at=NOW + timedelta(hours=100))
    fleet = freighter_fleet(1)
    await _run(state, hq, path, 2, fleet, profit=1_000_000)
    assert state.growth.mode == BUY
    state.reset_at = NOW + timedelta(hours=4)  # 2 h left at 80% of 1.0M/h-ish do not repay 4M
    await watch(hq, look(*fleet, at=NOW + timedelta(minutes=125), leased=["F0"]), state, CFG, path)
    assert state.growth.mode == HALT and "pay back" in state.growth.reason
