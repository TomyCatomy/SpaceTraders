"""Waking a probe asleep between rounds that an errand elsewhere is now for."""
import asyncio
from collections.abc import Callable
from datetime import datetime

from actors.scout import ScoutProbeState
from actors.scout.probe_state import ProbePhase
from actors.timed_reads import Want
from runtime.state import BaseState
from runtime.supervisor import Supervisor

SLEEPING = (ProbePhase.TRAVEL, ProbePhase.READ)  # a round's wait is before the next trip, or the next read here
_pending: set[asyncio.Task] = set()


def _asleep(state: BaseState, errands: dict[str, Want], now: datetime) -> ScoutProbeState | None:
    """The sleeping probe the tree waits in that is wanted elsewhere and not yet on its way."""
    leaf = state.active_path()[-1]
    if not isinstance(leaf, ScoutProbeState) or leaf.phase not in SLEEPING or leaf.errand or leaf.failures:
        return None
    want = errands.get(leaf.ship)
    if want is None or want.market == leaf.position or leaf.busy_until is None or leaf.busy_until <= now:
        return None
    return leaf


def _change(errands: dict[str, Want], now: datetime) -> Callable[[BaseState], None]:
    def apply(state: BaseState) -> None:
        if (leaf := _asleep(state, errands, now)) is not None:
            leaf.busy_until = None

    return apply


def wake(supervisor: Supervisor, live: list[BaseState], errands: dict[str, Want], now: datetime) -> None:
    """Not awaited: a change is applied between steps, which may be a while."""
    for state in live:
        if _asleep(state, errands, now) is not None:
            task = asyncio.create_task(supervisor.update(state.actor_id, _change(errands, now)))
            _pending.add(task)
            task.add_done_callback(_pending.discard)
