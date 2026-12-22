"""What a check returns, its thresholds (all guesses), and the timers kept in the persisted state."""
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Finding:
    key: str  # stable while the problem lasts, e.g. "feed:startup:feed:IRON"
    text: str  # what has no effect, and the likely cause


@dataclass(frozen=True)
class CheckThresholds:
    feed_buy_seconds: float = 1800.0  # a bought input's feed has delivered nothing for this long
    feed_extract_seconds: float = 3600.0  # ... a mined one's (extraction has to yield it first)
    feed_forget: float = 1800.0  # a label with no operation for this long is no longer fed (feed_retry is 600 s)
    pile_margin: int = 500_000  # credits above `gate_reserve` that count as piling up (at least `gate_surplus`)
    gate_stall_seconds: float = 3600.0
    material_idle_seconds: float = 1800.0
    unknown_flight_seconds: float = 3600.0  # an extractor's patience when its flight time is unknown
    work_seconds: float = 900.0  # ... and the least patience with a known one
    flight_factor: float = 1.5  # patience = flight x this + flight_grace
    flight_grace: float = 600.0
    gap_seconds: float = 900.0  # nothing was watched for this long: the clocks start again


def held(timers: dict, key: str, now: datetime, since: datetime | None = None) -> float:
    """Seconds since `timers[key]`, which is set (to `since`, else now) if missing."""
    start = timers.setdefault(key, (since or now).isoformat())
    return (now - datetime.fromisoformat(start)).total_seconds()


def minutes(seconds: float) -> str:
    return f"{int(seconds // 60)} min"
