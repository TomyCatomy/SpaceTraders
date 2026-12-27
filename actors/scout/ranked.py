"""
A lasting probe while HQ ranks the market reads (`actors/market_rank/`, `StepContext.ranked`): it has no rotation of
its own. It reads the market its state names (`queued`), and without one sleeps until the ranking gives it one
(`give`, applied between its steps). Probes of a limited run (`max_rounds`: a first read) scout as ever.
"""
from datetime import timedelta

from actors.scout.probe_state import ProbePhase, ScoutProbeState
from runtime.actor import StepContext
from runtime.state import BaseState

SLEEP = timedelta(minutes=10)  # the ranking wakes it sooner


def is_ranked(s: ScoutProbeState) -> bool:
    return s.max_rounds is None and bool(s.markets)


def rules(s: ScoutProbeState, ctx: StepContext) -> bool:
    """Whether the ranking says what `s` reads."""
    return ctx.ranked is not None and is_ranked(s)


def aim(s: ScoutProbeState, ctx: StepContext) -> bool:
    """Make the queued read the current market; False: none queued, asleep."""
    if s.queued is None:
        s.current, s.arrived = None, False
        s.round_started = s.busy_until = ctx.clock.now() + SLEEP  # equal: `parked`
        return False
    s.current = s.queued
    return True


def finish(s: ScoutProbeState) -> None:
    """The current market was read (or could not be): its queued read is done."""
    if s.queued == s.current:
        s.queued = None
    s.avoid = s.current if s.failures_in_row else None
    s.current, s.arrived = None, False


def idle(state: BaseState) -> ScoutProbeState | None:
    """The probe the tree waits in that can be given a read: ranked, none queued, between two trips, no errand."""
    leaf = state.active_path()[-1]
    if not isinstance(leaf, ScoutProbeState) or not is_ranked(leaf) or leaf.finished:
        return None
    if leaf.queued is not None or leaf.phase is not ProbePhase.TRAVEL or leaf.errand or leaf.paused or state.paused:
        return None
    return leaf


def post(state: BaseState, station: str | None, shipyard: bool) -> None:
    """Station the idle probe of `state` at `station` and send it there (None: it roves again)."""
    leaf = idle(state)
    if leaf is None:
        return
    leaf.station = station
    if station is not None:
        give(state, station, shipyard)


def give(state: BaseState, market: str, shipyard: bool) -> None:
    """Queue `market` on the idle probe of `state` and wake it; no-op if it is not idle any more."""
    leaf = idle(state)
    if leaf is None or market == leaf.avoid:
        return
    leaf.queued, leaf.busy_until = market, None
    if shipyard and market not in leaf.shipyards:  # a market outside its share: read the shipyard there too
        leaf.shipyards = [*leaf.shipyards, market]
