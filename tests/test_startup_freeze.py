"""The frozen-market detector: stale markets we did not trade, over enough reads spanning enough time."""
from datetime import UTC, datetime, timedelta

from support.cache import new_cache
from support.freeze import MARKETS, drifting_world, sample
from support.history import hq_over
from support.startup_obs import progress

from hq.price_summary import market_reads
from runtime.cache_tables import PriceHistoryRow
from scripts.startup.config import StartupConfig
from scripts.startup.freeze_note import note_freeze
from scripts.startup.observe_freeze import judge as judge_reads

CFG = StartupConfig()
M1 = MARKETS[0]


def sample_time(minutes: int) -> datetime:
    return datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minutes)


def judge(points, traded, cfg):
    """HQ's summary of the points, judged."""
    return judge_reads(market_reads(points, cfg.freeze_reads), traded, cfg)


def test_a_drifting_world_is_not_frozen():
    freeze = judge(sample(drifting_world(), 8), set(), CFG)
    assert (freeze.checked, freeze.stale, freeze.frozen) == (5, 0, False)


def test_a_frozen_world_is_detected_after_the_reads_spanning_the_minutes():
    server = drifting_world()
    points = sample(server, 2)  # drifting up to here
    server.freeze()
    points += sample(server, CFG.freeze_reads - 2)  # the first frozen read repeats the last drifted one
    assert not judge(points, set(), CFG).frozen  # the last 6 reads still include the first, drifted one
    points += sample(server, 1)
    freeze = judge(points, set(), CFG)
    assert (freeze.checked, freeze.stale, freeze.frozen) == (5, 5, True)


def test_too_few_reads_or_too_short_a_span_judge_nothing():
    server = drifting_world()
    server.freeze()
    assert judge(sample(server, CFG.freeze_reads - 1), set(), CFG).checked == 0
    assert judge(sample(drifting_world(), CFG.freeze_reads, every_minutes=1), set(), CFG).checked == 0  # 5 minutes
    assert judge([], set(), CFG).frozen is False


def test_a_market_we_traded_is_left_out_so_one_trade_is_no_false_positive_nor_a_hidden_freeze():
    server = drifting_world()
    server.freeze()
    points = sample(server, 8)
    freeze = judge(points, {M1}, CFG)
    assert (freeze.checked, freeze.stale, freeze.frozen) == (4, 4, True)
    assert judge(points, set(MARKETS), CFG).frozen is False  # everything traded: nothing to judge by


def test_the_share_of_stale_markets_decides():
    server = drifting_world()
    server.freeze()
    points = [p for p in sample(server, 8)]
    for n, p in enumerate(points):  # the market M1 moves: one of five stale markets is not stale
        if p.market == M1:
            points[n] = p.model_copy(update={"purchase_price": p.purchase_price + n})
    assert judge(points, set(), CFG).frozen is True  # 4/5 = 80 %
    assert judge(points, set(), StartupConfig(freeze_share=0.9)).frozen is False


def test_a_frozen_decision_is_logged_on_entering_and_leaving_only():
    server = drifting_world()
    prog, now = progress(), server.clock.now()
    server.freeze()
    frozen = judge(sample(server, 8), set(), CFG)
    assert note_freeze(prog, judge([], set(), CFG), now) is None  # nothing judged: no change
    first = note_freeze(prog, frozen, now)
    assert first is not None and first.startswith("frozen: true") and prog.freeze_since == now
    assert note_freeze(prog, frozen, now) is None  # still frozen: quiet
    server.unfreeze()
    moving = judge(sample(server, 8), set(), CFG)
    assert note_freeze(prog, moving, now).startswith("frozen: false") and prog.freeze_since is None
    assert note_freeze(prog, moving, now) is None and prog.frozen is False


def test_the_thresholds_are_config_fields():
    cfg = StartupConfig.from_dict({"freeze_reads": 3, "freeze_min_minutes": 10.0, "freeze_share": 0.5})
    assert (cfg.freeze_reads, cfg.freeze_min_minutes, cfg.freeze_share) == (3, 10.0, 0.5)
    assert StartupConfig.from_dict(cfg.as_dict()) == cfg


def test_unfreeze_does_not_make_up_the_frozen_time():
    server = drifting_world()
    server.freeze()
    before = server.snapshot()["prices"]
    server.clock.advance(3600)
    assert server.snapshot()["prices"] == before
    server.unfreeze()
    assert server.snapshot()["prices"] == before  # the hour is gone
    server.clock.advance(600)
    assert server.snapshot()["prices"] != before


async def test_hq_summarizes_the_reads_and_the_lowest_prices():
    cache, now = new_cache(), sample_time(0)
    with cache.engine.begin() as connection:
        for minute, price in ((0, 90), (10, 120), (20, 120)):
            connection.execute(PriceHistoryRow.__table__.insert().values(
                system="X1", market="M", good="G", at=sample_time(minute), purchase_price=price, sell_price=1,
                trade_volume=20, supply=None, activity=None))
    hq = hq_over(cache)
    [last_two] = await hq.market_reads("X1", now, 2)
    assert (last_two.market, last_two.reads, last_two.span_seconds, last_two.unchanged) == ("M", 2, 600.0, True)
    assert (await hq.market_reads("X1", now, 3))[0].unchanged is False
    assert await hq.price_lows("X1", now) == {"G": 90}
    assert await hq.price_lows("X1", sample_time(5)) == {"G": 120}
