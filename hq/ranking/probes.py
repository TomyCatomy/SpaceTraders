"""The running lasting probes as the ranking sees them, and setting a queue (or a station) on one."""
from datetime import datetime

from actors.market_rank import Probe, Snapshot
from actors.scout.probe_state import QueuedRead
from actors.scout.ranked import head, plan, post, probe_of
from runtime.state import BaseState
from runtime.supervisor import Supervisor


def _probe(top: BaseState, snapshot: Snapshot, now: datetime) -> Probe | None:
    state = probe_of(top)
    if state is None:
        return None
    at, speed = snapshot.ships.get(state.ship, (state.position, 0))
    only = None if state.balanced else frozenset(state.markets)
    avoid = state.avoid if state.avoid_until is not None and state.avoid_until > now else None
    return Probe(top.actor_id, state.ship, state.system, at, tuple(state.queue), head(state),
                 not (top.paused or state.paused), speed, only, state.station, avoid)


def probes_of(live: list[BaseState], snapshot: Snapshot, now: datetime) -> list[Probe]:
    """Also the busy ones (they are added to under way)."""
    return [p for top in live if (p := _probe(top, snapshot, now)) is not None]


async def queue(supervisor: Supervisor, probe: Probe, reads: list[QueuedRead], yards: set[str]) -> None:
    known = [read.market for read in probe.queue]
    await supervisor.update(probe.key, lambda state: plan(state, known, reads, yards))


async def station(supervisor: Supervisor, key: str, market: str | None, yards: set[str], now: datetime) -> None:
    await supervisor.update(key, lambda state: post(state, market, yards, now))
