"""ExtractCargo's state, the yield guesses, and what it does next."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from actors.holdroom import excess_units
from actors.supply import free_room
from actors.travel import TravelState
from models.fleet.ship import ShipCooldown
from runtime.actor import Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState

SURVEY_MARGIN = timedelta(seconds=30)  # a survey used for extracting must stay valid at least this much longer


# Units one extraction may yield per mount, a guess until the ship's own yields are seen (live yields vary).
YIELD_GUESS = {"I": 7, "II": 10, "III": 15}


MINE, SIPHON = "MINE", "SIPHON"


class ExtractError(Exception):
    """An extraction order that cannot work (no laser or siphon, no hold, another system). Permanent."""


def extractor_mounts(mounts: list[Any], mode: str) -> list[str]:
    """The mount symbols (models or strings) that extract in `mode`."""
    prefix = "MOUNT_MINING_LASER" if mode == MINE else "MOUNT_GAS_SIPHON"
    symbols = [m if isinstance(m, str) else m.symbol for m in mounts]
    return [m for m in symbols if m.startswith(prefix)]


def yield_guess(mounts: list[Any], mode: str) -> int:
    """The most one extraction is guessed to yield: YIELD_GUESS per extracting mount, by its tier."""
    return sum(YIELD_GUESS.get(m.rsplit("_", 1)[-1], YIELD_GUESS["I"]) for m in extractor_mounts(mounts, mode))


def cooldown_end(cooldown: ShipCooldown | None, now: datetime) -> datetime | None:
    if cooldown is None or cooldown.remainingSeconds <= 0:
        return None
    return cooldown.expiration or now + timedelta(seconds=cooldown.remainingSeconds)


class ExtractPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    JETTISON = "JETTISON"
    EXTRACT = "EXTRACT"  # wait out the cooldown, choose a survey
    EXTRACT_PLAIN = "EXTRACT_PLAIN"
    EXTRACT_SURVEY = "EXTRACT_SURVEY"
    SIPHON = "SIPHON"


DIRECT = frozenset({ExtractPhase.ORBIT, ExtractPhase.JETTISON, ExtractPhase.EXTRACT, ExtractPhase.EXTRACT_PLAIN,
                    ExtractPhase.EXTRACT_SURVEY, ExtractPhase.SIPHON})


class ExtractCargoState(BaseState):
    kind: Literal["extract_cargo"] = "extract_cargo"
    phase: ExtractPhase = ExtractPhase.SHIP

    ship: str | None = None  # set by whoever calls it
    at: str  # the asteroid (MINE) or gas giant (SIPHON)
    mode: str = MINE
    values: dict[str, float] = {}  # goods worth keeping -> value per unit; others are jettisoned (empty: keep all)
    keep: list[str] = ["FUEL"]  # never jettisoned
    min_value: float = 0.0  # goods in `values` worth less than this per unit are jettisoned too
    min_room: int | None = None  # stop once the free room is below this (None: the largest yield, seen or guessed)
    burn: bool = False
    time_value: float | None = None
    drift_escape: bool = False  # its trip to `at` may keep only the fuel to DRIFT out (TravelState.drift_escape)
    dump: list[str] = []  # goods jettisoned as soon as they are aboard (never FUEL, never a `keep` good)
    hold: list[str] = []  # kept goods the ship keeps in its own hold, in priority order, up to capacity - room_needed
    overflow: list[str] = []  # of `hold`: the goods whose units beyond that are jettisoned

    # The ship, as last seen (`good` and `held` only for see_ship / see_cargo).
    good: str = ""
    held: int = 0
    location: str | None = None
    system: str | None = None
    nav_status: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}
    cooldown_until: datetime | None = None  # server time
    guess: int = 0  # yield_guess of its mounts
    survey_signature: str | None = None

    # Bookkeeping (a request whose response was lost is not counted).
    extractions: int = 0
    max_yield: int = 0  # the largest single yield of the last hour
    yields: list[list[float]] = []  # [time, units] of the extractions of the last hour
    extracted: dict[str, int] = {}
    jettisoned: dict[str, int] = {}
    surveys_used: int = 0
    first_extract_at: datetime | None = None  # when the first extraction's cooldown began (for the yield rate)
    surveys_dropped: int = 0

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship is not None else set()

    def kept_values(self) -> dict[str, float]:
        """`values` with the goods it jettisons (worth less than `min_value`) at 0."""
        return {g: (v if v >= self.min_value else 0.0) for g, v in self.values.items()}

    def kept_units(self) -> int:
        """Units extracted less those jettisoned."""
        return max(0, sum(self.extracted.values()) - sum(self.jettisoned.values()))

    def room_needed(self) -> int:
        return self.min_room if self.min_room is not None else max(1, self.max_yield, self.guess)


def _junk(s: ExtractCargoState) -> dict[str, int]:
    """good -> units to jettison now: `dump` goods, goods aboard no market is known to buy (not in `values`) or worth
    less than `min_value`, and the `overflow` goods beyond what the hold may keep; never FUEL or `keep` goods."""
    values = s.kept_values()
    out = {g: n for g, n in sorted(s.cargo.items()) if n > 0 and g != "FUEL" and g not in s.keep and
           (g in s.dump or (s.values and values.get(g, 0) <= 0))}
    beyond = excess_units(s.cargo, s.hold, s.cargo_capacity, s.room_needed())
    return out | {g: n for g, n in beyond.items() if g in s.overflow}


def _next(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    if s.location != s.at or s.nav_status == "IN_TRANSIT":
        trip = TravelState(ship=s.ship, dest=s.at, dock=False, allow_burn=s.burn, time_value=s.time_value,
                           drift_escape=s.drift_escape)
        return Call(trip, then=ExtractPhase.ARRIVED)
    if s.nav_status != "IN_ORBIT":
        return ExtractPhase.ORBIT
    if _junk(s):
        return ExtractPhase.JETTISON
    if free_room(s) < s.room_needed():
        return None
    return ExtractPhase.EXTRACT
