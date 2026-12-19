"""The room an extractor keeps free is its largest single yield of the last hour, else its nominal yield."""
from actors.extract import ExtractCargoState
from actors.extraction import ExtractionState
from actors.extraction.dispatch import _yields
from actors.extraction.selling import reserve_room
from actors.holdroom import max_recent, recent_yields


def test_old_yields_fall_out_of_the_hour_and_repeats_are_not_counted_twice():
    window = recent_yields([[-5000.0, 9]], [[100.0, 3], [100.0, 3]], 200.0)
    assert window == [[100.0, 3]] and max_recent(window) == 3
    assert recent_yields(window, [[100.0, 3]], 200.0) == window


def test_the_reserve_is_the_recent_maximum_then_the_nominal_yield():
    s = ExtractionState(sites=[], guess={"M1": 7})
    node = ExtractCargoState(ship="M1", at="X-A", yields=[[10.0, 12], [20.0, 5]])
    _yields(s, "M1", node, 100.0)
    assert reserve_room(s, "M1") == 12
    _yields(s, "M1", ExtractCargoState(ship="M1", at="X-A"), 100.0 + 7200)  # the hour has passed: nothing measured
    assert reserve_room(s, "M1") == 7
