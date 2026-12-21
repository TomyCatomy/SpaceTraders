"""The SurveyWaypoint actor and its steps."""
from datetime import datetime

from actors.fetch import FetchShipState, FetchWaypointsState
from actors.survey.pick import SurveyError, can_survey, pick_waypoint
from actors.survey.state import SurveyPhase, SurveyState, _matches, _note_cooldown, _stop
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub
from runtime.writeback import note_response, note_ship


async def fetch_ship(s: SurveyState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=SurveyPhase.SAW_SHIP)


async def saw_ship(s: SurveyState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    if not can_survey(ship.mounts):
        raise SurveyError(f"{s.ship} has no surveyor mount")
    _see_ship(s, ship, ctx)
    if s.waypoint is None:
        return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=SurveyPhase.PICK)
    if system_of(s.waypoint) != s.system:
        raise SurveyError(f"{s.waypoint} is not in {s.system}, where {s.ship} is; the survey actor does not jump")
    return SurveyPhase.TRAVEL


def _see_ship(s: SurveyState, ship: Ship, ctx: StepContext) -> None:
    nav = ship.nav
    s.system, s.nav_status = nav.systemSymbol, nav.status
    s.position = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
    _note_cooldown(s, ship.cooldown, ctx.clock.now())


async def pick(s: SurveyState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.waypoint = pick_waypoint(waypoints, s.goods, s.position)
    if s.waypoint is None:
        raise SurveyError(f"no surveyable waypoint (asteroid types) in {s.system}")
    return SurveyPhase.TRAVEL


async def travel(s: SurveyState, ctx: StepContext) -> Outcome:
    if s.position == s.waypoint and s.nav_status != "IN_TRANSIT":
        return SurveyPhase.ORBIT
    trip = TravelState(ship=s.ship, dest=s.waypoint, dock=False, drift_escape=s.one_way)
    return Call(trip, then=SurveyPhase.ARRIVED)


async def arrived(s: SurveyState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)  # a failed trip fails the survey
    s.position, s.nav_status = s.waypoint, trip.nav_status  # DOCKED after a refuel stop on the last hop
    s.trip_seconds = trip.planned_seconds
    return SurveyPhase.ORBIT


async def orbit(s: SurveyState, ctx: StepContext) -> Outcome:
    if s.nav_status != "IN_ORBIT":
        result = await ctx.api.fleet.orbit(s.ship)
        note_response(ctx, s.ship, result)
        s.nav_status = result.nav.status
    return SurveyPhase.SURVEY


async def survey(s: SurveyState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    if _stop(s, ctx, now):
        return None
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until  # the runner sleeps (plus its margin), then this step runs again
        return SurveyPhase.SURVEY
    result = await ctx.api.fleet.create_survey(s.ship)
    note_response(ctx, s.ship, result)  # the cooldown; the surveys are stored below
    now = ctx.clock.now()
    _surveyed(s, ctx, result, now)
    if _stop(s, ctx, now):
        return None  # done: no need to wait out the last cooldown
    s.busy_until = s.cooldown_until
    return SurveyPhase.SURVEY


def _surveyed(s: SurveyState, ctx: StepContext, result, now: datetime) -> None:
    """Store the surveys in the cache, if it takes them, and count them."""
    store = getattr(ctx.cache, "store_surveys", None)
    if store is not None:
        store(result.surveys, now)
    s.surveys_made += 1
    s.surveys_found += len(result.surveys)
    s.last_survey_at = now
    s.last_signatures = [survey.signature for survey in result.surveys]
    if s.goods:
        s.last_best_share = max((survey.share(good) for survey in result.surveys for good in s.goods), default=0.0)
    if s.target_valid is not None:
        s.own.update({survey.signature: survey.expiration for survey in result.surveys
                      if _matches(s, survey.goods())})
    _note_cooldown(s, result.cooldown, now)


class SurveyWaypoint(Actor[SurveyState]):
    State = SurveyState
    steps = {
        SurveyPhase.SHIP: fetch_ship,
        SurveyPhase.SAW_SHIP: saw_ship,
        SurveyPhase.PICK: pick,
        SurveyPhase.TRAVEL: travel,
        SurveyPhase.ARRIVED: arrived,
        SurveyPhase.ORBIT: orbit,
        SurveyPhase.SURVEY: survey,
    }
    priority = Priority.MOVEMENT

    @staticmethod
    async def reconcile(s: SurveyState, ctx: StepContext) -> None:
        """In ORBIT and SURVEY (direct requests): re-read the ship's position, status and cooldown (one GET)."""
        if s.phase not in (SurveyPhase.ORBIT, SurveyPhase.SURVEY):
            return  # the other phases only Call sub-actors (which reconcile themselves) or decide
        ship = await ctx.api.fleet.get_ship(s.ship)
        note_ship(ctx, ship)
        _see_ship(s, ship, ctx)
        if s.nav_status == "IN_TRANSIT" or s.position != s.waypoint:
            s.phase = SurveyPhase.TRAVEL
        else:
            s.phase = SurveyPhase.ORBIT if s.nav_status != "IN_ORBIT" else SurveyPhase.SURVEY

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SurveyError) or is_permanent_error(error)
