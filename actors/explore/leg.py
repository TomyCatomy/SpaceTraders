"""ScoutLeg: one probe scouts its system with the system's other probes, until the first full read is complete."""
from datetime import timedelta
from enum import StrEnum
from typing import Literal

from actors.explore.state import MAX_FAILURES, POLL_LEG, ExploreError
from actors.fetch import FetchShipState, FetchWaypointsState
from actors.scout import DEFAULT_REFRESH, ScoutProbeState, idle_markets, system_shares
from actors.travel import STATIC_MAX_AGE
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, Status, finished_sub

MAX_STALLS = 3  # rounds in a row that read nothing new before the leg stops waiting for an unreadable waypoint


class LegPhase(StrEnum):
    SHIP = "SHIP"  # read the ship (where is it?)
    SAW_SHIP = "SAW_SHIP"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    PLAN = "PLAN"  # the probe's share of the system's markets, or done
    SCOUTED = "SCOUTED"  # a round (or, for `forever`, the probe's run) ended


class ScoutLegState(BaseState):
    kind: Literal["explore_leg"] = "explore_leg"
    phase: LegPhase = LegPhase.SHIP

    ship: str
    system: str
    forever: bool = False  # keep scouting until cancelled; else DONE once the system's first read is complete
    poll: timedelta = POLL_LEG
    refresh: timedelta = DEFAULT_REFRESH

    at: str | None = None  # the waypoint the probe is at
    rounds: int = 0
    failures: int = 0
    unread: int | None = None  # markets and shipyards unread after the last round
    stalls: int = 0  # rounds in a row that left `unread` as it was
    complete: bool = False  # the first read was complete (or stopped being waitable) when the leg ended

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def parked(self) -> str | None:
        """A `forever` leg between rounds: the probe stays and re-scouts (a claim waiting on the other probes)."""
        waiting = self.forever and self.phase is LegPhase.PLAN and self.busy_until is not None
        return f"{self.ship} scouting {self.system} until cancelled" if waiting else None


def _reader(ctx: StepContext):
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or ctx.supervisor is None:
        raise ExploreError("exploring needs a cache with a reader and a supervisor")
    return reader


def _done_reading(s: ScoutLegState, ctx: StepContext) -> bool:
    """The system's first read is complete (or no market was read for MAX_STALLS rounds in a row: e.g. a shipyard
    that is no marketplace, which no scout reads)."""
    read = _reader(ctx).first_read(s.system)
    s.unread = None if read is None else len(read.unread_markets) + len(read.unread_shipyards)
    return read is not None and read.complete


async def fetch_ship(s: ScoutLegState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=LegPhase.SAW_SHIP)


async def saw_ship(s: ScoutLegState, ctx: StepContext) -> Outcome:
    nav = finished_sub(s, FetchShipState).result.nav
    s.at = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=LegPhase.SAW_WAYPOINTS)


async def saw_waypoints(s: ScoutLegState, ctx: StepContext) -> Outcome:
    finished_sub(s, FetchWaypointsState)
    return LegPhase.PLAN


def _starting(s: ScoutLegState, running: list[BaseState]) -> dict[str, str | None]:
    """This probe and the system's other legs, where they are: legs planning at once must cut the same split."""
    legs = [a for a in running if isinstance(a, ScoutLegState) and not a.finished and a.system == s.system]
    return {a.ship: a.at for a in legs if a.at is not None} | {s.ship: s.at}


async def plan(s: ScoutLegState, ctx: StepContext) -> Outcome:
    reader = _reader(ctx)
    if not s.forever and (_done_reading(s, ctx) or s.stalls >= MAX_STALLS):
        s.complete = s.stalls < MAX_STALLS
        return None
    known = reader.waypoints(s.system)
    running = ctx.supervisor.running()
    share = [] if known is None else system_shares(s.system, known.value, running, _starting(s, running),
                                                   idle_markets(reader, known.value)).get(s.ship, [])
    if not share:  # every market is the other probes' business for now: look again later
        s.busy_until = ctx.clock.now() + s.poll
        return LegPhase.PLAN
    yards = [w.symbol for w in known.value if w.symbol in share and any(t.symbol == "SHIPYARD" for t in w.traits or [])]
    probe = ScoutProbeState(ship=s.ship, system=s.system, markets=share, shipyards=yards, refresh=s.refresh,
                            balanced=True, max_rounds=None if s.forever else 1)
    return Call(probe, then=LegPhase.SCOUTED)


async def scouted(s: ScoutLegState, ctx: StepContext) -> Outcome:
    probe = finished_sub(s, ScoutProbeState, allow_failed=True)
    s.rounds += 1
    if probe.status is not Status.DONE:
        s.failures += 1
        if s.failures >= MAX_FAILURES:
            raise ExploreError(f"{s.ship} cannot scout {s.system}: {probe.last_error}")
        return LegPhase.SHIP  # where is it now?
    before = s.unread
    done = _done_reading(s, ctx)
    s.stalls = s.stalls + 1 if before is not None and not done and s.unread == before else 0
    s.busy_until = None if done and not s.forever else ctx.clock.now() + s.poll  # the next round, or the end
    return LegPhase.PLAN


class ScoutLeg(Actor[ScoutLegState]):
    """Steps read through fetch sub-actors and `Call` the probe; nothing to reconcile."""
    State = ScoutLegState
    steps = {
        LegPhase.SHIP: fetch_ship,
        LegPhase.SAW_SHIP: saw_ship,
        LegPhase.SAW_WAYPOINTS: saw_waypoints,
        LegPhase.PLAN: plan,
        LegPhase.SCOUTED: scouted,
    }
    priority = Priority.BACKGROUND

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ExploreError) or is_permanent_error(error)
