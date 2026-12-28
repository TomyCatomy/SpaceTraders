"""The ranking's formula, base scores, stations and queueing (pure)."""
from datetime import UTC, datetime, timedelta

import pytest

from actors.market_rank import Market, Probe, RankWeights, base_scores, choose, floors, released, scores, select
from actors.market_rank.base import weights_of
from actors.market_rank.inputs import Price
from actors.market_rank.score import jumps_from
from actors.scout.probe_state import QueuedRead
from actors.scout.tiers import Tiers

NOW = datetime(2026, 1, 1, tzinfo=UTC)
W = RankWeights()
COORDS = {"S-A-1": (0, 0), "S-A-2": (10, 0), "S-A-3": (900, 0)}
SYSTEMS = dict.fromkeys(COORDS, "S-A")


def market(name: str, system: str = "S-A", age: float | None = 60, idle: bool = False) -> Market:
    return Market(name, system, None if age is None else NOW - timedelta(minutes=age), idle)


def probe(ship: str, at: str = "S-A-1", queued: tuple[str, ...] = (), head: str | None = None,
          station: str | None = None, only=None, open: bool = True) -> Probe:
    return Probe(ship, ship, "S-A", at, tuple(QueuedRead(market=m) for m in queued), head, open, 9, only, station)


def queues(found) -> dict[str, list[str]]:
    return {p.ship: [r.market for r in reads] for p, reads in found.plans}


def test_the_score_is_age_over_the_target_discounted_by_jumps_beyond_the_typical():
    markets = [market("S-A-1", age=360), market("T-1", "T", age=360), market("U-1", "U", age=1120),
               market("I", age=360, idle=True), market("J", age=30), market("N", age=None)]
    found = scores(markets, {"S-A-1": 1.0, "T-1": 1.0, "U-1": 0.5, "J": 1.0}, {"S-A": 0, "T": 5}, None, NOW, W)
    # typical: 0 jumps; J is not due yet; U-1 has no way to a trading ship (capped at 360)
    # all but J are unread for `max_interval` or more: 100 ahead
    assert found == {"S-A-1": 109, "T-1": 104.5, "U-1": 100 + 1120 / W.max_interval,
                     "N": 100 + W.never_age / W.best_interval}


def test_stopped_tiers_leave_only_the_never_read():
    stopped = Tiers(1e9, {})
    assert scores([market("S-A-1"), market("N", age=None)], {}, {}, stopped, NOW, W).keys() == {"N"}


def test_jumps_go_through_built_gates_only():
    links = {"A": ["B", "C"], "B": ["D"], "C": ["E"]}
    assert jumps_from(["A"], links, {"C"}) == {"A": 0, "B": 1, "D": 2}


def test_base_score_pairs_a_good_across_jumps_and_ignores_fuel():
    goods = {"A-1": [("IRON", "EXPORT", Price(100, 90, 20)), ("FUEL", "EXCHANGE", Price(1, 9, 20))],
             "B-1": [("IRON", "IMPORT", Price(400, 300, 10))], "C-1": [("IRON", "IMPORT", Price(0, 9000, 10))]}
    systems = {"A-1": "A", "B-1": "B", "C-1": "C"}
    found = base_scores(goods, systems, {"A": ["B"], "B": ["A", "C"], "C": ["B"]}, set(), 1)
    assert found == {"A-1": 2000, "B-1": 2000, "C-1": 0}  # C is two jumps from the only source
    assert weights_of(found, W) == {"A-1": 1.0, "B-1": 1.0, "C-1": pytest.approx((40 / 180) ** 2)}


def test_stations_are_the_top_fraction_and_an_incumbent_needs_beating_by_the_bonus():
    w = RankWeights(station_fraction=0.5)
    base = {"a": 100, "b": 90, "c": 80, "d": 0}
    assert select(base, set(), w) == ["a", "b"]
    assert select(base, {"c"}, w) == ["a", "c"]  # 80 x 1.25 beats 90


def test_released_stations_are_paced_and_floors_add_a_probe_for_the_rest():
    w = RankWeights(stations_pending=1)
    assert released(["a", "b", "c"], {"c"}, w) == ["a", "c"]
    systems = {"a": "X", "b": "X", "c": "Y", "d": "Y"}
    assert floors(["a", "b", "c"], systems, set(systems)) == {"X": 2, "Y": 2}


def test_each_read_goes_to_the_probe_there_soonest_and_the_waterline_is_the_best_left():
    score = {"S-A-1": 10.0, "S-A-2": 50.0, "S-A-3": 40.0}
    w = RankWeights(queue_factor=1, rate_per_minute=2)
    found = choose([probe("P1"), probe("P2", "S-A-3")], score, SYSTEMS, COORDS, w)
    assert queues(found) == {"P1": ["S-A-2"], "P2": ["S-A-3"]}
    assert (found.waterline, found.waterline_market, found.queued, found.longest) == (10.0, "S-A-1", 0, 1)


def test_one_probe_takes_several_ordered_by_score_against_the_flight():
    score = {"S-A-1": 10.0, "S-A-2": 50.0, "S-A-3": 90.0}
    found = choose([probe("P1")], score, SYSTEMS, COORDS, W)
    assert queues(found) == {"P1": ["S-A-2", "S-A-3", "S-A-1"]} and found.waterline == 0.0  # S-A-3 is 42 min off


def test_the_market_under_way_stays_first():
    score = {"S-A-2": 50.0, "S-A-3": 1.0}
    found = choose([probe("P1", queued=("S-A-3",), head="S-A-3")], score, SYSTEMS, COORDS, W)
    assert queues(found) == {"P1": ["S-A-3", "S-A-2"]}


def test_queue_limit_counts_every_queued_read():
    score = dict.fromkeys(COORDS, 40.0) | {"S-A-2": 50.0}
    w = RankWeights(queue_factor=1, rate_per_minute=2)
    probes = [probe("P1", queued=("S-A-1",)), probe("P2"), probe("P3")]
    found = choose(probes, score, SYSTEMS, COORDS, w)
    assert [k.market for k in found.picks] == ["S-A-2"] and found.waterline == 40.0 and found.queued == 1
    assert choose(probes, score, SYSTEMS, COORDS, RankWeights(queue_factor=0)).picks == []


def test_a_paused_probes_queue_neither_counts_nor_grows():
    found = choose([probe("P1", queued=("S-A-2",), open=False), probe("P2")], {"S-A-2": 5.0}, SYSTEMS, COORDS, W)
    assert queues(found) == {"P2": ["S-A-2"]} and found.queued == 0


def test_a_stationed_probe_reads_its_market_only_and_the_others_leave_it_alone():
    score = {"S-A-1": 10.0, "S-A-2": 50.0, "S-A-3": 40.0}
    found = choose([probe("P1", station="S-A-2"), probe("P2", "S-A-3")], score, SYSTEMS, COORDS, W)
    assert {(k.probe.ship, k.market) for k in found.picks} == {("P1", "S-A-2"), ("P2", "S-A-3"), ("P2", "S-A-1")}


def test_a_rover_drops_a_market_that_got_its_own_probe_or_left_its_list():
    score = dict.fromkeys(COORDS, 5.0)
    rover = probe("P2", queued=("S-A-2", "S-A-3"), only=frozenset({"S-A-2"}))
    found = choose([probe("P1", station="S-A-2"), rover], score, SYSTEMS, COORDS, RankWeights(queue_factor=0))
    assert queues(found) == {"P2": []}


def test_markets_no_probe_can_serve_are_counted_apart():
    found = choose([probe("P1")], {"S-A-2": 5.0, "T-1": 99.0}, {"S-A-2": "S-A", "T-1": "T"}, COORDS, W)
    assert (found.unserved, found.unserved_best, found.waterline) == (1, 99.0, 0.0)


@pytest.mark.parametrize("good", ["ANTIMATTER", "HYDROCARBON"])
def test_antimatter_and_hydrocarbon_count_in_the_base_score_like_any_good(good):
    goods = {"A-1": [(good, "EXCHANGE", Price(100, 90, 10))], "B-1": [(good, "IMPORT", Price(400, 300, 10))]}
    found = base_scores(goods, {"A-1": "A", "B-1": "B"}, {"A": ["B"], "B": ["A"]}, set(), 1)
    assert found == {"A-1": 2000, "B-1": 2000}
