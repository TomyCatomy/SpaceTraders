"""
SurveyWaypoint: a ship with a surveyor mount surveys an asteroid-type waypoint again and again, and every survey goes
to the cache, where a mining actor finds the best one for the good it wants (`CacheReader.best_survey`) and the
waypoints rich in a good (`CacheReader.waypoint_yield`).

`SurveyState(ship, waypoint=None, goods=[], max_surveys=None, target_valid=None, min_validity=10 min)`:
- **Where:** `waypoint`, or (None) one the actor picks in the ship's system from the waypoint list (cached up to
  STATIC_MAX_AGE): asteroid types only (`SURVEYABLE_TYPES`), those whose deposit traits suggest the most `goods`
  first (`TRAIT_GOODS`: an approximation, the traits do not list goods), then the nearest; stripped ones last
  (`pick_waypoint`, pure).
- **Phases:** SHIP (`Call(FetchShip)`, fresh) -> SAW_SHIP (no surveyor mount: `SurveyError`, permanent; a waypoint in
  another system too) -> [PICK, after `Call(FetchWaypoints)`] -> TRAVEL (`Call(TravelState(dock=False))`, skipped if
  the ship is there) -> ARRIVED -> ORBIT (only if the trip did not end in orbit: a refuel stop on the last hop docks) ->
  SURVEY, repeated.
- **SURVEY** checks the stop conditions, waits out the reactor cooldown with `busy_until` (no polling), makes one
  survey request, stores the surveys with `SqlFetchCache.store_surveys` (if the context's cache has it; an upsert by
  signature) and notes the new cooldown. Stops after `max_surveys` survey requests, or once `target_valid` surveys of
  the waypoint (with a deposit of one of `goods`, if given) stay valid for `min_validity` more (counted in the cache,
  plus the ones this actor made, `own`), or runs until cancelled when both are None.
- **Crash safety.** A survey is not idempotent on the server (each request makes new surveys), but repeating one is
  harmless except for the cooldown. Reconcile (in ORBIT and SURVEY, the phases that make direct requests) reads the
  ship (one GET): its position and status send the actor back to TRAVEL or ORBIT if needed, and its `cooldown` is
  waited out before the next survey, so a survey made just before a crash is never followed by a request that hits
  the cooldown. Surveys whose response was lost are simply lost; `surveys_made` / `surveys_found` count only the
  answers seen. A 409 cooldown conflict (4000) is retried after that reconcile.

Priority MOVEMENT: one request per cooldown (about 70 s), and surveys expire, so they should not starve behind
background scouting; it stays below INCOME.
"""
import math
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from actors.fetch import FetchShipState, FetchWaypointsState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Mount, ShipCooldown
from models.systems.waypoint import Waypoint
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.leases import ship_lease
from runtime.state import BaseState, finished_sub
from runtime.writeback import note_response, note_ship

SURVEYABLE_TYPES = ("ENGINEERED_ASTEROID", "ASTEROID_FIELD", "ASTEROID", "ASTEROID_BASE")  # preference on ties
# Which goods a deposit trait suggests. Approximate: the API does not say which goods a trait stands for.
TRAIT_GOODS: dict[str, frozenset[str]] = {
    "COMMON_METAL_DEPOSITS": frozenset({"IRON_ORE", "COPPER_ORE", "ALUMINUM_ORE"}),
    "PRECIOUS_METAL_DEPOSITS": frozenset({"SILVER_ORE", "GOLD_ORE", "PLATINUM_ORE"}),
    "RARE_METAL_DEPOSITS": frozenset({"URANITE_ORE", "MERITIUM_ORE"}),
    "MINERAL_DEPOSITS": frozenset({"QUARTZ_SAND", "SILICON_CRYSTALS", "PRECIOUS_STONES", "DIAMONDS"}),
    "ICE_CRYSTALS": frozenset({"ICE_WATER", "AMMONIA_ICE", "LIQUID_HYDROGEN", "LIQUID_NITROGEN"}),
}
DEFAULT_MIN_VALIDITY = timedelta(minutes=10)
DEFAULT_TARGET = 10  # the survey job's default `target`


class SurveyError(Exception):
    """A survey order that cannot work (no surveyor, no surveyable waypoint, another system). Permanent."""


def can_survey(mounts: list[Mount] | list[str]) -> bool:
    """Whether a ship with these mounts (models or symbols) has a surveyor."""
    return any((m if isinstance(m, str) else m.symbol).startswith("MOUNT_SURVEYOR") for m in mounts)


def _traits(w: Waypoint) -> set[str]:
    return {t.symbol for t in w.traits or []} | {m.symbol for m in w.modifiers or []}


def pick_waypoint(waypoints: list[Waypoint], goods: list[str], position: str | None) -> str | None:
    """
    The waypoint to survey for `goods`: a surveyable type; most wanted goods suggested by its traits first (with no
    goods every candidate ties), not STRIPPED before stripped, then the nearest to `position`, then by type
    (`SURVEYABLE_TYPES` order) and symbol. None if the list has no surveyable waypoint. Pure.
    """
    coords = {w.symbol: (w.x, w.y) for w in waypoints}
    here = coords.get(position, (0, 0))
    wanted = set(goods)

    def rank(w: Waypoint) -> tuple:
        traits = _traits(w)
        suggested = set().union(*(TRAIT_GOODS.get(t, frozenset()) for t in traits))
        return (-len(wanted & suggested), "STRIPPED" in traits, math.hypot(w.x - here[0], w.y - here[1]),
                SURVEYABLE_TYPES.index(w.type), w.symbol)

    candidates = [w for w in waypoints if w.type in SURVEYABLE_TYPES]
    return min(candidates, key=rank).symbol if candidates else None


class SurveyPhase(StrEnum):
    SHIP = "SHIP"  # fetch the ship
    SAW_SHIP = "SAW_SHIP"  # check its mounts; fetch the waypoints if the target is to be picked
    PICK = "PICK"  # pick the waypoint
    TRAVEL = "TRAVEL"  # fly there (unless there)
    ARRIVED = "ARRIVED"  # take the trip's outcome
    ORBIT = "ORBIT"  # orbit, unless known to be in orbit
    SURVEY = "SURVEY"  # stop, wait out the cooldown, or survey


class SurveyState(BaseState):
    kind: Literal["survey"] = "survey"
    phase: SurveyPhase = SurveyPhase.SHIP

    ship: str
    waypoint: str | None = None  # None: picked in the ship's system (`pick_waypoint`)
    goods: list[str] = []  # wanted goods: steer the pick and the `target_valid` count; empty: any
    max_surveys: int | None = None  # stop after this many survey requests (each returns 1+ surveys)
    target_valid: int | None = None  # stop once this many surveys of the waypoint (with a wanted good) are valid ...
    min_validity: timedelta = DEFAULT_MIN_VALIDITY  # ... for at least this much longer
    # Both None: survey until cancelled.

    # The ship, as last seen.
    system: str | None = None
    position: str | None = None  # where it is, or where it is flying to
    nav_status: str | None = None  # None: unknown (after a trip)
    cooldown_until: datetime | None = None  # its reactor cooldown, server time

    # Progress (bookkeeping: a survey whose answer was lost is not counted).
    surveys_made: int = 0  # survey requests answered
    surveys_found: int = 0  # surveys they returned
    own: dict[str, datetime] = {}  # with target_valid: signature -> expiration of our matching surveys, still valid
    last_survey_at: datetime | None = None
    last_signatures: list[str] = []  # the last request's surveys
    last_best_share: float | None = None  # the highest share of a wanted good in them (with goods)
    stop_reason: str | None = None

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


def _note_cooldown(s: SurveyState, cooldown: ShipCooldown, now: datetime) -> None:
    if cooldown.remainingSeconds <= 0:
        s.cooldown_until = None
    else:
        s.cooldown_until = cooldown.expiration or now + timedelta(seconds=cooldown.remainingSeconds)


def _matches(s: SurveyState, deposits: list[str]) -> bool:
    return not s.goods or any(good in s.goods for good in deposits)


def _valid_count(s: SurveyState, ctx: StepContext, now: datetime) -> int:
    """Surveys of the waypoint with a wanted good, valid for `min_validity` more: the cache's and our own."""
    until = now + s.min_validity
    s.own = {sig: exp for sig, exp in s.own.items() if exp > now}
    signatures = {sig for sig, exp in s.own.items() if exp > until}
    reader = getattr(ctx.cache, "reader", None)
    if reader is not None and hasattr(reader, "surveys"):
        for good in s.goods or [None]:
            signatures |= {v.signature for v in reader.surveys(waypoint=s.waypoint, good=good, valid_at=until)}
    return len(signatures)


def _stop(s: SurveyState, ctx: StepContext, now: datetime) -> bool:
    if s.max_surveys is not None and s.surveys_made >= s.max_surveys:
        s.stop_reason = f"made {s.surveys_made} survey request(s)"
        return True
    if s.target_valid is not None:
        valid = _valid_count(s, ctx, now)
        if valid >= s.target_valid:
            s.stop_reason = f"{valid} valid survey(s) of {s.waypoint} (target {s.target_valid})"
            return True
    return False


# --- steps -------------------------------------------------------------------------------------------------------

async def fetch_ship(s: SurveyState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=SurveyPhase.SAW_SHIP)


async def saw_ship(s: SurveyState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    if not can_survey(ship.mounts):
        raise SurveyError(f"{s.ship} has no surveyor mount")
    nav = ship.nav
    s.system = nav.systemSymbol
    s.position = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
    s.nav_status = nav.status
    _note_cooldown(s, ship.cooldown, ctx.clock.now())
    if s.waypoint is None:
        return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=SurveyPhase.PICK)
    if system_of(s.waypoint) != s.system:
        raise SurveyError(f"{s.waypoint} is not in {s.system}, where {s.ship} is; the survey actor does not jump")
    return SurveyPhase.TRAVEL


async def pick(s: SurveyState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.waypoint = pick_waypoint(waypoints, s.goods, s.position)
    if s.waypoint is None:
        raise SurveyError(f"no surveyable waypoint (asteroid types) in {s.system}")
    return SurveyPhase.TRAVEL


async def travel(s: SurveyState, ctx: StepContext) -> Outcome:
    if s.position == s.waypoint and s.nav_status != "IN_TRANSIT":
        return SurveyPhase.ORBIT
    return Call(TravelState(ship=s.ship, dest=s.waypoint, dock=False), then=SurveyPhase.ARRIVED)


async def arrived(s: SurveyState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)  # a failed trip fails the survey
    s.position, s.nav_status = s.waypoint, trip.nav_status  # DOCKED after a refuel stop on the last hop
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
    if _stop(s, ctx, now):
        return None  # done: no need to wait out the last cooldown
    s.busy_until = s.cooldown_until
    return SurveyPhase.SURVEY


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
        nav = ship.nav
        s.nav_status = nav.status
        s.position = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
        _note_cooldown(s, ship.cooldown, ctx.clock.now())
        if nav.status == "IN_TRANSIT" or s.position != s.waypoint:
            s.phase = SurveyPhase.TRAVEL
        elif nav.status != "IN_ORBIT":
            s.phase = SurveyPhase.ORBIT
        else:
            s.phase = SurveyPhase.SURVEY

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SurveyError) or is_permanent_error(error)


# --- the survey job ----------------------------------------------------------------------------------------------

def survey_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> SurveyState | None:
    """
    Survey with a ship that has a surveyor. Params (all optional): `waypoint` (None: picked in the ship's system, as
    the actor would from the cached waypoints), `goods` (list), `target` (valid surveys wanted, default
    DEFAULT_TARGET; null: survey until cancelled), `min_validity` (seconds, default 600), `max_surveys`.
    Declines ships without a surveyor, a waypoint in another system, and, with a cache, when it already holds
    `target` surveys of the waypoint (with a wanted good) valid for `min_validity` more. Without a cached waypoint
    list, a picked waypoint is unknown, so the count is over the whole system.
    """
    if not ship.can_survey:
        return None
    waypoint = params.get("waypoint")
    if waypoint is not None and system_of(waypoint) != ship.system:
        return None
    goods = list(params.get("goods") or [])
    target = params.get("target", DEFAULT_TARGET)
    min_validity = timedelta(seconds=params.get("min_validity", DEFAULT_MIN_VALIDITY.total_seconds()))
    reader = context.reader
    if target is not None and reader is not None and hasattr(reader, "survey_count"):
        where = {"waypoint": waypoint}
        if waypoint is None:
            cached = reader.waypoints(ship.system)
            picked = None if cached is None else pick_waypoint(cached.value, goods, ship.waypoint)
            where = {"waypoint": picked} if picked is not None else {"system": ship.system}
        if reader.survey_count(**where, goods=goods, valid_at=context.now + min_validity) >= target:
            return None
    return SurveyState(ship=ship.symbol, waypoint=waypoint, goods=goods, target_valid=target,
                       max_surveys=params.get("max_surveys"), min_validity=min_validity)


JOBS.register("survey", survey_job, "survey an asteroid with a surveyor ship until enough valid surveys are cached "
                                    "(params: waypoint, goods, target, min_validity, max_surveys)", wants_context=True)
