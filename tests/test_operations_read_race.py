"""A sync HQ route reads the operations in a worker thread while the loop notes actors that end."""
from datetime import datetime, timezone

from actors.dispatcher import DispatcherState
from actors.dispatcher import operations as views
from actors.travel import TravelState

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class _Clock:
    def now(self):
        return NOW


class _Supervisor:
    ctx = type("Ctx", (), {"clock": _Clock()})

    def running(self):
        return []

    def get(self, actor_id):
        return None


def _ended(i: int) -> TravelState:
    return TravelState(actor_id=f"t{i}", ship=f"S-{i}", dest="X1-TEST-A")


def test_an_actor_ending_during_a_read_does_not_break_it(monkeypatch):
    layer = views._OperationViews()
    layer._supervisor = _Supervisor()
    layer._dispatcher_state = DispatcherState
    layer._init_operations()
    for i in range(views.ENDED_KEPT):
        layer._note_ended(_ended(i))
    is_operation, late = views.is_operation, [_ended(views.ENDED_KEPT)]

    def ending_meanwhile(state):  # the loop thread, between two steps of the read
        if late:
            layer._note_ended(late.pop())
        return is_operation(state)

    monkeypatch.setattr(views, "is_operation", ending_meanwhile)
    assert len(layer._records_by_id()) == views.ENDED_KEPT
    records = layer._records_by_id()  # the oldest was dropped for the newest
    assert "t0" not in records and f"t{views.ENDED_KEPT}" in records
