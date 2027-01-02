"""ScoutLeg: one probe scouts its system with the system's other probes, until the first full read is complete
(or, with `yards`, only reads the ship prices there, before anything else)."""
from actors.explore.leg_state import LegPhase, ScoutLegState
from actors.explore.leg_yards import at_yard, read_yard
from actors.explore.state import MAX_FAILURES, ExploreError
from actors.fetch import FetchShipState, FetchWaypointsState, known_ship
from actors.scout import ScoutProbeState, errand_priority, idle_markets, system_shares
from actors.travel import WAYPOINTS_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import BaseState, Status, finished_sub

MAX_STALLS = 3  # rounds in a row that read nothing new before the leg stops waiting for an unreadable waypoint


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
    # A new leg takes the cached ship; after a failed round it asks the server where the probe is.
    return Call(known_ship(s.ship, s.failures > 0), then=LegPhase.SAW_SHIP)


async def saw_ship(s: ScoutLegState, ctx: StepContext) -> Outcome:
    nav = finished_sub(s, FetchShipState).result.nav
    s.at = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
    return Call(FetchWaypointsState(system=s.system, max_age=WAYPOINTS_MAX_AGE), then=LegPhase.SAW_WAYPOINTS)


async def saw_waypoints(s: ScoutLegState, ctx: StepContext) -> Outcome:
    finished_sub(s, FetchWaypointsState)
    return LegPhase.PLAN


def _starting(s: ScoutLegState, running: list[BaseState]) -> dict[str, str | None]:
    """This probe and the system's other legs, where they are: legs planning at once must cut the same split."""
    legs = [a for a in running if isinstance(a, ScoutLegState) and a.system == s.system
            and a.yards is None and not a.finished]
    return {a.ship: a.at for a in legs if a.at is not None} | {s.ship: s.at}


async def plan(s: ScoutLegState, ctx: StepContext) -> Outcome:
    reader = _reader(ctx)
    if s.yards is not None:
        if not s.yards:
            return None
        return Call(TravelState(ship=s.ship, dest=s.yards[0], dock=False), then=LegPhase.AT_YARD)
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
                            balanced=True, max_rounds=None if s.forever else 1,
                            reread=s.reread if s.forever else None)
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
        LegPhase.AT_YARD: at_yard,
        LegPhase.READ_YARD: read_yard,
    }
    priority = Priority.BACKGROUND

    @classmethod
    def priority_for(cls, state: ScoutLegState) -> int:
        return errand_priority(state, cls.priority)

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ExploreError) or is_permanent_error(error)
