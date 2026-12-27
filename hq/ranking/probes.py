"""The running lasting probes as the ranking sees them, and posting a queue (or a station) to one."""
from datetime import datetime

from actors.market_rank import Probe, Snapshot
from actors.scout.probe_state import QueuedRead
from actors.scout.ranked import head, plan, post, probe_of
from hq.ranking.outbox import Outbox
from runtime.state import BaseState


def _probe(top: BaseState, snapshot: Snapshot, now: datetime, outbox: Outbox) -> Probe | None:
    found = probe_of(top)
    if found is None:
        return None
    state = outbox.view(top.actor_id, found)
    at, speed = snapshot.ships.get(state.ship, (state.position, 0))
    only = None if state.balanced else frozenset(state.markets)
    avoid = state.avoid if state.avoid_until is not None and state.avoid_until > now else None
    return Probe(top.actor_id, state.ship, state.system, at, tuple(state.queue), head(state),
                 not (top.paused or state.paused), speed, only, state.station, avoid)


def probes_of(live: list[BaseState], snapshot: Snapshot, now: datetime, outbox: Outbox) -> list[Probe]:
    """Also the busy ones (they are added to under way)."""
    return [p for top in live if (p := _probe(top, snapshot, now, outbox)) is not None]


def queue(outbox: Outbox, probe: Probe, reads: list[QueuedRead], yards: set[str]) -> None:
    known = [read.market for read in probe.queue]
    outbox.post(probe.key, lambda state: plan(state, known, reads, yards))


def station(outbox: Outbox, key: str, market: str | None, yards: set[str], now: datetime) -> None:
    outbox.post(key, lambda state: post(state, market, yards, now))
