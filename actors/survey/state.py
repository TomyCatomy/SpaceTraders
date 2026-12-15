"""SurveyWaypoint's state, and when it has enough valid surveys."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Literal

from actors.survey.pick import DEFAULT_MIN_VALIDITY
from models.fleet.ship import ShipCooldown
from runtime.actor import StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState


class SurveyPhase(StrEnum):
    SHIP = "SHIP"  # fetch the ship
    SAW_SHIP = "SAW_SHIP"  # check its mounts; fetch the waypoints if the target is to be picked
    PICK = "PICK"  # pick the waypoint
    TRAVEL = "TRAVEL"  # fly there (unless there)
    ARRIVED = "ARRIVED"  # take the trip's outcome
    ORBIT = "ORBIT"  # orbit, unless known to be in orbit
    SURVEY = "SURVEY"  # stop, wait out the cooldown, or survey


class SurveyState(BaseState):
    member_role: ClassVar[str] = "surveyor"  # what its ship is in an operation (the members protocol)
    kind: Literal["survey"] = "survey"
    phase: SurveyPhase = SurveyPhase.SHIP

    ship: str
    waypoint: str | None = None  # None: picked in the ship's system (`pick_waypoint`)
    goods: list[str] = []  # wanted goods: steer the pick and the `target_valid` count; empty: any
    max_surveys: int | None = None  # stop after this many survey requests (each returns 1+ surveys)
    target_valid: int | None = None  # stop once this many surveys of the waypoint (with a wanted good) are valid ...
    min_validity: timedelta = DEFAULT_MIN_VALIDITY  # ... for at least this much longer
    # Both None: survey until cancelled.
    one_way: bool = False  # fly there keeping only the fuel to DRIFT out where no CRUISE escape fits (a far site)

    trip_seconds: int | None = None  # the trip's planned flight time (the cost of a far site)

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
