"""The expand script tunes HQ's `min_stop_profit` from the value HQ holds, towards the request usage target."""
from datetime import timedelta

from support.expand import hooks, options, world

from runtime.clock import FakeClock
from runtime.store import StateStore
from runtime.trade_settings import TradeSettings
from scripts.common.stop_threshold import KEY, threshold_actions
from scripts.expand import ExpandConfig, run_expand
from scripts.expand.progress import ExpandProgress

T0 = FakeClock().now()


class Hq:
    def __init__(self, share: float):
        self.share, self.asked = share, []

    async def min_stop_profit(self):
        return 400

    async def request_share(self, minutes):
        self.asked.append(minutes)
        return self.share


async def test_a_new_record_keeps_hqs_value_and_moves_it_after_one_interval():
    hq, cfg, progress = Hq(0.4), ExpandConfig(), ExpandProgress(agent="A")
    assert await threshold_actions(hq, progress, T0, cfg) == []
    assert await threshold_actions(hq, progress, T0 + timedelta(minutes=9), cfg) == []
    [moved] = await threshold_actions(hq, progress, T0 + timedelta(minutes=10), cfg)
    assert moved.command.min_stop_profit == 200 and "was 400" in moved.text and hq.asked == [10]


async def test_the_run_moves_the_stored_value_down_while_requests_are_scarce(tmp_path):
    server, store = world(), StateStore.in_memory()
    TradeSettings(store.engine).set_min_stop_profit(1000)
    progress = await run_expand(options(tmp_path, threshold_interval=60.0), hooks(server, store))

    moves = [d for d in progress.decisions if d.key == KEY]
    assert moves and "(was 1000)" in moves[0].text and all(d.ok for d in moves)
    assert TradeSettings(store.engine).min_stop_profit() < 1000
