"""The one feeding pause: when it starts, what it holds, how it ends and what it reports."""
import math
from datetime import timedelta
from types import SimpleNamespace

from support.startup import GATE, config
from support.startup_obs import NOW, observation, progress

from models.systems.supply_chain import SupplyChain
from runtime.cache.reader_history import PricePoint
from runtime.cache.reader_ledger import LedgerEntry
from scripts.startup.experiment import feed_test, held_market
from scripts.startup.phases import decide
from scripts.startup.plan import Maker, build_plan
from scripts.startup.progress import Phase, Progress

CHAIN = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON"], "IRON": ["IRON_ORE"]})
MAKERS = {"FAB_MATS": [Maker(market="F52", supply="HIGH")], "IRON": [Maker(market="H60", supply="HIGH")]}
RICH = 2_000_000
H = timedelta(hours=1)
STAGES = ((250_000, 1.4),)  # surplus() is on only with price stages


class Reader:
    def __init__(self, ledger=(), prices=()):
        self.entries, self.points = list(ledger), list(prices)

    def ledger(self, since=None, limit=None):
        return self.entries

    def price_history(self, market, good, since=None, limit=None):
        return [p for p in self.points if since is None or p.at >= since]


def _sale(at):
    return LedgerEntry(id=1, at=at, ship="A-9", actor_id="s", actor_kind="supply_plan", kind="SELL", amount=100,
                       waypoint="F52", good="IRON", units=10)


def _run():
    run = progress(Phase.GATE)
    run.plan = build_plan(NOW, GATE, {"FAB_MATS": 100}, CHAIN, MAKERS, {})
    return run


def _obs(now=NOW, feeding=True, credits=RICH):
    running = [SimpleNamespace(kind="supply_plan", market="F52", good="IRON", parent_id=None)] if feeding else []
    return observation("FPPHH", credits=credits, now=now, gate_needs={"FAB_MATS": 100}, resting={"FAB_MATS": 1000},
                       chain=CHAIN, running=running)


def _points(start, hours, rate):
    """Price reads every quarter hour, the gap to 1000 closing at `rate` per hour."""
    quarters = [i / 4 for i in range(int(hours * 4) + 1)]
    return [PricePoint.model_construct(at=start + H * t, purchase_price=round(1000 + 500 * math.exp(-rate * t)),
                                       trade_volume=20) for t in quarters]


def test_it_starts_only_with_a_surplus_and_feeding_long_enough():
    cfg, reader, run = config(gate_stages=STAGES), Reader([_sale(NOW - 3 * H)]), _run()
    assert feed_test(_obs(credits=200_000), run, reader, cfg) == []
    assert feed_test(_obs(feeding=False), run, reader, cfg) == []
    assert feed_test(_obs(), run, Reader([_sale(NOW - H)]), cfg) == []
    off = config(gate_stages=STAGES, feed_test_seconds=0)
    assert feed_test(_obs(), run, reader, off) == [] and run.feed_test is None
    [(key, text)] = feed_test(_obs(), run, reader, cfg)
    assert key == "feed_test" and "F52" in text and held_market(run, cfg) == "F52"
    assert not [a for a in decide(Phase.GATE, _obs(feeding=False), run, cfg) if a.key.startswith("feed:F52")]


def test_the_pause_counts_from_the_last_feed_survives_a_restart_and_happens_once():
    cfg, reader, run = config(gate_stages=STAGES), Reader([_sale(NOW - 3 * H)]), _run()
    feed_test(_obs(), run, reader, cfg)
    assert feed_test(_obs(NOW + H), run, reader, cfg) == [] and run.feed_test.quiet is None  # still running
    feed_test(_obs(NOW + H, feeding=False), run, reader, cfg)
    run = Progress.model_validate_json(run.model_dump_json())
    assert feed_test(_obs(NOW + 2 * H, feeding=False), run, reader, cfg) == []
    reader.points = _points(NOW - 3 * H, 2, 0.5) + _points(NOW + H, 2, 0.2)
    [(_, text)] = feed_test(_obs(NOW + 3 * H, feeding=False), run, reader, cfg)
    assert "0.20/h (1 idle stretches, 2.0 h)" in text and "fed 0.50/h" in text and "too little" not in text
    assert run.feed_test.ended == NOW + 3 * H and held_market(run, cfg) is None
    assert feed_test(_obs(NOW + 9 * H), run, reader, cfg) == []


def test_it_says_when_there_is_too_little_data():
    cfg, reader, run = config(gate_stages=STAGES), Reader([_sale(NOW - 3 * H)]), _run()
    feed_test(_obs(), run, reader, cfg)
    [(_, text)] = feed_test(_obs(NOW + 4 * H), run, reader, cfg)  # the feeds never ended
    assert "too little data" in text and held_market(run, cfg) is None
