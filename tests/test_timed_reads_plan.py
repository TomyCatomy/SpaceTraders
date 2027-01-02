"""The timed reads' board and which probe is sent after a wanted market, and when (pure)."""
from datetime import UTC, datetime, timedelta

from actors.timed_reads import Board, ErrandRules, ProbeAt, Want, assign, flight_seconds

NOW = datetime(2030, 1, 1, tzinfo=UTC)
COORDS = {"X-S-A": (0, 0), "X-S-B": (90, 0), "X-S-C": (900, 0)}
RULES = ErrandRules()  # lead 60 s, 45 s to set off, 240 s early at most


def at(seconds: float) -> datetime:
    return NOW + timedelta(seconds=seconds)


def want(market: str = "X-S-B", by: float = 3600, required: bool = False) -> Want:
    return Want(market, at(by), at(by + 300), required)


def probe(ship: str = "P1", where: str = "X-S-A", markets=("X-S-A",), free: float = 0) -> ProbeAt:
    return ProbeAt(ship, "X-S", frozenset(markets), where, at(free), 9)


def sent(wants, probes, held=None) -> dict[str, str]:
    return {ship: w.market for ship, w in assign(wants, probes, COORDS, NOW, RULES, held or {}).items()}


def test_a_flight_takes_the_cruise_time():
    assert flight_seconds("X-S-A", "X-S-B", 9, COORDS) == 265
    assert flight_seconds("X-S-A", "X-S-A", 9, COORDS) == 0
    assert flight_seconds("X-S-A", "X-S-Z", 9, COORDS) is None


def test_a_probe_leaves_only_when_it_must():
    # 45 s to set off, 265 s flying, read 60 s before: with 240 s to spare at most it goes from 610 s before on
    assert sent([want(by=620)], [probe()]) == {}
    assert sent([want(by=600)], [probe()]) == {"P1": "X-S-B"}


def test_the_probe_that_gets_there_first_goes_and_stays_on_it():
    near, far = probe("P1", "X-S-B"), probe("P2", "X-S-C")
    assert sent([want(by=200)], [far, near]) == {"P1": "X-S-B"}
    assert sent([want(by=500)], [near, far], held={"P2": want(by=900)}) == {"P2": "X-S-B"}
    assert sent([want("X-T-A", by=200)], [near]) == {}  # another system: no probe to send


def test_too_late_it_goes_only_where_the_decision_would_lack_the_market():
    assert sent([want(by=100)], [probe()]) == {}
    assert sent([want(by=100, required=True)], [probe()]) == {"P1": "X-S-B"}
    assert sent([want(by=500)], [probe(free=300)]) == {}  # busy: arrival at 610, after the moment


def test_one_probe_a_market_and_no_more_than_allowed():
    probes, wants = [probe("P1"), probe("P2")], [want(by=400), want("X-S-C", by=400, required=True)]
    assert sent(wants, probes) == {"P1": "X-S-B", "P2": "X-S-C"}
    one = ErrandRules(max_errands=1)
    assert len(assign(wants, probes, COORDS, NOW, one, {})) == 1


def test_the_board_keeps_each_owners_set_and_the_earliest_moment():
    board = Board()
    board.replace("a", [want(by=900), want("X-S-C", by=50)])
    board.replace("b", [want(by=800, required=True)])
    assert [(w.market, w.by, w.required) for w in board.wants(NOW)] == [
        ("X-S-C", at(50), False), ("X-S-B", at(800), True)]
    board.replace("b", [])
    assert [(w.market, w.by) for w in board.wants(at(400))] == [("X-S-B", at(900))]  # C has expired
