"""Effect checks: the judgement on plain facts, and `check` over a real cache."""
import json
from datetime import timedelta

from support.cache import new_cache
from support.history import hq_over
from support.startup import A1, GATE, config
from support.startup_obs import NOW, observation, progress

from actors.build_gate import BuildGateState
from actors.extraction import ExtractionState, SiteSpec
from models.systems.jump_gate import Construction, ConstructionMaterial
from models.systems.market import Market, MarketItem, TradeGood
from scripts.startup.checks import CheckThresholds, check
from scripts.startup.checks.extraction import judge_extractors
from scripts.startup.checks.facts import ExtractorFact, FeedFact, GateFact, MaterialFact
from scripts.startup.checks.feeds import judge_feeds
from scripts.startup.checks.gate import judge_materials, judge_pile
from scripts.startup.past import take_checked
from scripts.startup.progress import Phase
from scripts.startup.snapshot import Snapshot

TH = CheckThresholds()
WATCHED = CheckThresholds(gap_seconds=1e9)  # tests that jump ahead between two looks
FEED = "startup:feed:IRON"


def later(minutes: float):
    return NOW + timedelta(minutes=minutes)


def keys(findings):
    return [f.key for f in findings]


def test_a_feed_that_delivers_nothing_across_restarts_is_reported_until_units_arrive():
    state = {}
    first = {FEED: FeedFact(active=True, started=NOW, delivered={"a": 0}, why="priced out")}
    assert judge_feeds(NOW, first, state, TH) == []
    second = {FEED: FeedFact(active=True, delivered={"b": 0}, why="priced out")}
    found = judge_feeds(later(31), second, state, TH)
    assert keys(found) == [f"feed:{FEED}"] and "priced out" in found[0].text
    second[FEED].delivered = {"b": 5}
    assert judge_feeds(later(32), second, state, TH) == []
    assert judge_feeds(later(50), second, state, TH) == []
    assert judge_feeds(later(63), second, state, TH)  # 5 units, then nothing more
    assert judge_feeds(later(64), {}, state, TH) == [] and state == {}


def test_a_mined_feed_gets_an_hour():
    state, feeds = {}, {FEED: FeedFact(active=True, started=NOW, extracts=True)}
    assert judge_feeds(later(59), feeds, state, TH) == []
    assert judge_feeds(later(60), feeds, state, TH)


def test_idle_credits_with_a_still_gate_for_an_hour():
    state, cfg = {}, config()
    gate = GateFact(2_000_000, {"FAB_MATS": 10}, "no BuildGate runs")
    assert judge_pile(NOW, gate, state, cfg, TH) == []
    assert keys(judge_pile(later(60), gate, state, cfg, TH)) == ["gate:stalled"]
    moved = GateFact(2_000_000, {"FAB_MATS": 30}, "")
    assert judge_pile(later(61), moved, state, cfg, TH) == []
    assert judge_pile(later(180), GateFact(100_000, moved.fulfilled, ""), state, cfg, TH) == [] and state == {}


def test_a_cheap_material_nobody_buys():
    state = {}
    idle = {"FAB_MATS": MaterialFact(remaining=50, price=1000, ceiling=1500)}
    assert judge_materials(NOW, idle, state, TH) == []
    assert keys(judge_materials(later(30), idle, state, TH)) == ["gate:material:FAB_MATS"]
    idle["FAB_MATS"].bought_at = later(31)
    assert judge_materials(later(32), idle, state, TH) == []
    idle["FAB_MATS"].bought_at = None  # out of the window: 30 min after the purchase it is reported again
    assert judge_materials(later(61), idle, state, TH)
    assert judge_materials(later(62), {}, state, TH) == [] and state == {}


def test_extractor_patience_follows_the_flight_and_resets_on_production():
    state = {}
    far = ExtractorFact("miner", "B", ["cycles:0"], flight=2000, why="x")
    unknown = ExtractorFact("miner", "B", ["cycles:0"], why="x")
    ships = {"A-1": far, "A-2": unknown}
    assert judge_extractors(NOW, ships, state, TH) == []
    far.flight = 0  # arrived: it keeps the patience of the flight it had
    assert judge_extractors(later(59), ships, state, TH) == []
    assert keys(judge_extractors(later(60), ships, state, TH)) == ["extraction:A-1", "extraction:A-2"]
    far.marks = ["cycles:0", "cargo:IRON_ORE:4"]
    assert keys(judge_extractors(later(61), ships, state, TH)) == ["extraction:A-2"]


def test_a_surveyor_with_valid_surveys_is_not_idle():
    state = {}
    ships = {"A-1": ExtractorFact("surveyor", "B", ["s1"], idle_ok=True, flight=10)}
    judge_extractors(NOW, ships, state, TH)
    assert judge_extractors(later(120), ships, state, TH) == []
    ships["A-1"] = ExtractorFact("surveyor", "B", [], flight=10, why="x")
    assert judge_extractors(later(125), ships, state, TH) == []
    assert judge_extractors(later(140), ships, state, TH)


def test_check_reads_the_cache_and_persists_only_plain_data():
    cache = new_cache()
    site = Construction(symbol=GATE, isComplete=False,
                        materials=[ConstructionMaterial(tradeSymbol="FAB_MATS", required=100, fulfilled=0)])
    cache.note_construction(site, NOW)
    build = BuildGateState(system="X1-TEST", gate=GATE, max_unit_price=0)
    mining = ExtractionState(system="X1-TEST", sites=[SiteSpec(waypoint=A1, mode="MINE", extractors=["A-3"])])
    op = {"id": "f1", "labels": ["startup", FEED], "status": "starting", "started_at": NOW.isoformat()}
    obs = observation("FPM", credits=2_000_000, running=[build, mining], operations={"f1": op},
                      gate_needs={"FAB_MATS": 100})
    state = {}
    assert check(obs, progress(Phase.FLEET), cache.reader, config(), state) == []
    obs.now = later(61)
    found = check(obs, progress(Phase.FLEET), cache.reader, config(), json.loads(json.dumps(state)), WATCHED)
    assert keys(found) == [f"feed:{FEED}", "gate:stalled", "extraction:A-3"]


def test_a_material_under_its_ceiling_is_read_from_the_cache():
    cache = new_cache()
    market = Market(symbol=A1, exports=[MarketItem(symbol="FAB_MATS", name="f", description="f")], imports=[],
                    exchange=[], tradeGoods=[TradeGood(symbol="FAB_MATS", type="EXPORT", tradeVolume=20,
                                                             supply="HIGH", purchasePrice=1000, sellPrice=500)])
    cache.note_market("X1-TEST", market, NOW)
    build = BuildGateState(system="X1-TEST", gate=GATE, max_unit_price=1500)
    obs = observation(running=[build], gate_needs={"FAB_MATS": 100})
    state = {}
    check(obs, progress(Phase.FLEET), cache.reader, config(), state)
    obs.now = later(30)
    found = check(obs, progress(Phase.FLEET), cache.reader, config(), state, WATCHED)
    assert keys(found) == ["gate:material:FAB_MATS"]


async def test_units_sold_by_the_ledger_count_for_a_feed():
    cache = new_cache()
    op = {"id": "f1", "labels": [FEED], "status": "running", "started_at": NOW.isoformat()}
    obs = observation(operations={"f1": op})
    state = {}
    check(obs, progress(), cache.reader, config(), state)
    cache.note_ledger([{"key": "k", "at": later(40), "kind": "SELL", "amount": 10, "ship": "A-1", "good": "IRON",
                        "units": 3, "waypoint": A1, "actor_id": None, "actor_kind": None, "operation_id": "f1"}],
                      later(40))
    obs.now = later(41)
    snap = Snapshot(view=None)
    await take_checked(hq_over(cache), snap, obs.now)
    obs.feed_sales = snap.feed_sales
    assert obs.feed_sales == {("f1", "IRON"): 3}
    assert check(obs, progress(), cache.reader, config(), state) == []


def test_a_new_cooldown_marks_a_miner_as_working_though_its_hold_looks_unchanged():
    from types import SimpleNamespace as NS

    from scripts.startup.checks.observe_extraction import _marks

    def reader(ends):
        ship = NS(cargo=NS(inventory=[]), cooldown=NS(expiration=ends))
        return NS(ship=lambda _: NS(value=ship))

    state = NS(cycles={}, yields={})
    assert _marks(state, reader(NOW), "A-1") != _marks(state, reader(later(1)), "A-1")


def test_the_clocks_start_again_after_an_unwatched_gap():
    cache, state = new_cache(), {}
    op = {"id": "f1", "labels": [FEED], "status": "running", "started_at": NOW.isoformat()}
    obs = observation(operations={"f1": op})
    check(obs, progress(), cache.reader, config(), state)
    obs.now = later(160)  # the process was stopped
    assert check(obs, progress(), cache.reader, config(), state) == []
