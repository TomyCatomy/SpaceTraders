"""MineGood's state, and what it does next."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from actors.supply import AcquireState, free_room
from actors.travel import TravelState
from models.fleet.ship import Mount, ShipCooldown
from runtime.actor import Call, Outcome, StepContext

SURVEY_MARGIN = timedelta(seconds=30)  # a survey used for extracting must stay valid at least this much longer


SURVEY_MISS_EXTRACTIONS = 3  # after a survey without the good, extract this often before surveying again


DEFAULT_KEEP = ("FUEL",)  # goods never jettisoned besides the one mined


class MiningError(Exception):
    """A mining order that cannot work (no mining laser, no hold, another system). Permanent."""


def can_mine(mounts: list[Mount] | list[str]) -> bool:
    """Whether a ship with these mounts (models or symbols) has a mining laser."""
    return any((m if isinstance(m, str) else m.symbol).startswith("MOUNT_MINING_LASER") for m in mounts)


def _cooldown_end(cooldown: ShipCooldown | None, now: datetime) -> datetime | None:
    if cooldown is None or cooldown.remainingSeconds <= 0:
        return None
    return cooldown.expiration or now + timedelta(seconds=cooldown.remainingSeconds)


class MinePhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    JETTISON = "JETTISON"
    SURVEY = "SURVEY"
    EXTRACT = "EXTRACT"  # wait out the cooldown, choose a survey
    EXTRACT_PLAIN = "EXTRACT_PLAIN"
    EXTRACT_SURVEY = "EXTRACT_SURVEY"


DIRECT = frozenset({MinePhase.ORBIT, MinePhase.JETTISON, MinePhase.SURVEY, MinePhase.EXTRACT, MinePhase.EXTRACT_PLAIN,
                    MinePhase.EXTRACT_SURVEY})


class MineGoodState(AcquireState):
    kind: Literal["acquire_mine"] = "acquire_mine"
    phase: MinePhase = MinePhase.SHIP

    keep: list[str] = list(DEFAULT_KEEP)  # other goods it never jettisons
    survey: bool = True  # with a surveyor mount and a cache: survey when no valid survey with the good is cached

    baseline: dict[str, int] = {}  # other goods aboard at the first read: never jettisoned
    cooldown_until: datetime | None = None  # server time
    can_survey: bool = False
    survey_signature: str | None = None  # the survey chosen for the next extraction (loaded from the cache)
    survey_after: int = 0  # survey again only once `extractions` reaches this

    # Bookkeeping (a request whose response was lost is not counted).
    extractions: int = 0
    extracted: int = 0  # units of the good
    jettisoned: dict[str, int] = {}
    surveys_made: int = 0
    surveys_dropped: int = 0
    last_yield: str | None = None


def _junk(s: MineGoodState) -> list[str]:
    return sorted(g for g, n in s.cargo.items()
                  if g != s.good and g not in s.keep and n > s.baseline.get(g, 0))


def _reader(ctx: StepContext) -> Any:
    reader = getattr(ctx.cache, "reader", None)
    return reader if reader is not None and hasattr(reader, "best_survey") else None


def _wants_survey(s: MineGoodState, ctx: StepContext, now: datetime) -> bool:
    if not (s.survey and s.can_survey and s.extractions >= s.survey_after):
        return False
    reader = _reader(ctx)
    if reader is None or getattr(ctx.cache, "store_surveys", None) is None:
        return False  # nowhere to keep surveys
    return reader.best_survey(s.at, s.good, now + SURVEY_MARGIN) is None


def _next(s: MineGoodState, ctx: StepContext) -> Outcome:
    if s.location != s.at or s.nav_status == "IN_TRANSIT":
        trip = TravelState(ship=s.ship, dest=s.at, dock=False, use_cargo_fuel=False, allow_burn=s.burn,
                           time_value=s.time_value)
        return Call(trip, then=MinePhase.ARRIVED)
    if s.nav_status != "IN_ORBIT":
        return MinePhase.ORBIT
    if _junk(s):
        return MinePhase.JETTISON
    if s.held >= s.start_held + s.units or free_room(s) <= 0:
        return None
    return MinePhase.SURVEY if _wants_survey(s, ctx, ctx.clock.now()) else MinePhase.EXTRACT
