"""
A lasting probe while HQ ranks the market reads (`actors/market_rank/`, `StepContext.ranked`): it has no rotation of
its own. It goes to and reads the markets of its queue (`ScoutProbeState.queue`), the next first, and with an empty
one sleeps until the ranking gives it more (`plan`, applied between its steps, also while it is under way: the market
it is at or flying to stays the head). Probes of a limited run (`max_rounds`: a first read) scout as ever.
"""
from datetime import datetime, timedelta

from actors.scout.probe_state import QueuedRead, ScoutProbeState
from runtime.actor import StepContext
from runtime.state import BaseState

SLEEP = timedelta(minutes=10)  # the ranking wakes it sooner
AVOID = timedelta(minutes=30)  # a failed read is not queued again for this long (or until another succeeds)


def is_ranked(s: ScoutProbeState) -> bool:
    return s.max_rounds is None and bool(s.markets)


def rules(s: ScoutProbeState, ctx: StepContext) -> bool:
    """Whether the ranking says what `s` reads."""
    return ctx.ranked is not None and is_ranked(s)


def aim(s: ScoutProbeState, ctx: StepContext) -> bool:
    """Make the head of the queue the current market; False: nothing queued, asleep."""
    if not s.queue:
        s.current, s.arrived = None, False
        s.round_started = s.busy_until = ctx.clock.now() + SLEEP  # equal: `parked`
        return False
    s.current = s.queue[0].market
    return True


def finish(s: ScoutProbeState, now: datetime) -> None:
    """The current market was read (or could not be): its queued read is done."""
    s.queue = [read for read in s.queue if read.market != s.current]
    s.avoid = s.current if s.failures_in_row else None
    s.avoid_until = now + AVOID if s.failures_in_row else None
    s.current, s.arrived = None, False


def probe_of(state: BaseState) -> ScoutProbeState | None:
    """The ranked probe the tree runs, whatever it is doing (also under way)."""
    found = next((s for s in state.active_path() if isinstance(s, ScoutProbeState)), None)
    return None if found is None or found.finished or not is_ranked(found) else found


def head(s: ScoutProbeState) -> str | None:
    """The queued market it is at or on its way to: stays first."""
    return s.current if not s.errand and s.current in s.queued_markets() else None


def _wake(s: ScoutProbeState) -> None:
    """Asleep with something to read now (`parked`); other waits (an arrival, an errand) stay."""
    if s.queue and s.parked() is not None:
        s.busy_until = None


def _shipyards(s: ScoutProbeState, yards: set[str]) -> None:
    """A market outside its share that is a shipyard: read the shipyard there too."""
    new = [m for m in s.queued_markets() if m in yards and m not in s.shipyards]
    if new:
        s.shipyards = [*s.shipyards, *new]


def plan(state: BaseState, known: list[str], queue: list[QueuedRead], yards: set[str]) -> None:
    """The ranking's queue for the probe of `state`, worked out while it held the markets `known`: what it has read
    since stays gone, and the market it is on stays first."""
    probe = probe_of(state)
    if probe is None:
        return
    held = set(probe.queued_markets())
    done = set(known) - held
    queue = [read for read in queue if read.market not in done and read.market != probe.avoid]
    queue.sort(key=lambda read: read.market != head(probe))  # stable
    probe.queue = queue
    _shipyards(probe, yards)
    _wake(probe)


def post(state: BaseState, station: str | None, yards: set[str], now: datetime) -> None:
    """Station the probe of `state` at `station` (None: it roves again): its queue is that market alone, after the
    one it is on."""
    probe = probe_of(state)
    if probe is None:
        return
    probe.station = station
    kept = [read for read in probe.queue if read.market == head(probe)]
    if station is not None and station not in (read.market for read in kept):
        kept.append(QueuedRead(market=station, since=now))
    probe.queue = kept
    _shipyards(probe, yards)
    _wake(probe)
