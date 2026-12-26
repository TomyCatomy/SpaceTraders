"""A probe sent after a wanted market (`actors/timed_reads/`): it goes there, stays until HQ's timed read has been
made (the want then leaves the board), and goes on with its rounds. The read is not the probe's."""
from datetime import timedelta
from typing import Any

from actors.scout.probe_state import ProbePhase, ScoutProbeState
from actors.scout.rotation import move_on
from client.scheduler import Priority
from runtime.actor import Outcome, StepContext

HOLD_POLL = timedelta(seconds=15)
GO_ON: Any = object()  # `take`: nothing to decide here (None already means the probe is done)


def priority(state: Any, default: int) -> int:
    """MOVEMENT while the tree runs a probe on an errand: BACKGROUND requests waited 2-8 minutes."""
    while state is not None:
        if getattr(state, "errand", False):
            return Priority.MOVEMENT
        state = state.sub
    return default


def _want(s: ScoutProbeState, ctx: StepContext) -> Any:
    return None if ctx.errands is None else ctx.errands.errand(s.ship)


def elsewhere(s: ScoutProbeState, ctx: StepContext) -> bool:
    """Sent to another market than the one at hand: leave this one's read out (its requests would hold it up)."""
    want = _want(s, ctx)
    if want is None or want.market == s.position:
        return False
    s.errand = True
    return True


def arrived_at_errand(s: ScoutProbeState, ctx: StepContext) -> bool:
    want = _want(s, ctx)
    if want is None or want.market != s.position:
        return False
    s.errand = True
    return True


def take(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    """Aim at the errand, or hold there; GO_ON: go on as usual (towards `current`)."""
    want = _want(s, ctx)
    if want is None:
        if not s.errand:
            return GO_ON
        s.errand = False
        if s.current != s.position:
            s.current = None  # the way there was not finished: choose again
            return GO_ON
        s.arrived = True
        return move_on(s, ctx)  # the market was read while we held
    s.errand, s.current, s.arrived = True, want.market, False
    if s.position != want.market:
        return GO_ON
    s.arrived, s.busy_until = True, ctx.clock.now() + HOLD_POLL
    return ProbePhase.TRAVEL
