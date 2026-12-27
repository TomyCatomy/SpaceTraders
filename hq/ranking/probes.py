"""The running lasting probes as the ranking sees them, and queueing a read (or a station) on one."""
from actors.market_rank import Pick, Probe, Snapshot
from actors.scout import ScoutProbeState
from actors.scout.ranked import give, idle, is_ranked, post
from runtime.state import BaseState
from runtime.supervisor import Supervisor


def _probe(top: BaseState, snapshot: Snapshot) -> Probe | None:
    leaf = top.active_path()[-1]
    state = next((s for s in top.active_path() if isinstance(s, ScoutProbeState)), None)
    if state is None or state.finished or not is_ranked(state):
        return None
    at, speed = snapshot.ships.get(state.ship, (state.position, 0))
    only = None if state.balanced else frozenset(state.markets)
    free = state is leaf and idle(top) is not None
    queued = None if state.errand else state.queued  # a freighter's errand is outside the queue
    return Probe(top.actor_id, state.ship, state.system, at, queued, free, speed, only, state.station, state.avoid)


def probes_of(live: list[BaseState], snapshot: Snapshot) -> list[Probe]:
    """Also the busy ones (their queued read counts, and their system is served)."""
    return [p for top in live if (p := _probe(top, snapshot)) is not None]


async def queue(supervisor: Supervisor, pick: Pick, shipyard: bool) -> None:
    await supervisor.update(pick.probe.key, lambda state: give(state, pick.market, shipyard))


async def station(supervisor: Supervisor, key: str, market: str | None, shipyard: bool) -> None:
    await supervisor.update(key, lambda state: post(state, market, shipyard))
