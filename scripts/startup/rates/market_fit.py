"""The pure fit behind market.py: a price step per lot and a recovery rate from price reads and our purchases."""
import math
from dataclasses import dataclass
from datetime import datetime, timedelta

DEFAULT_STEP = 0.09  # seen on one run (FAB_MATS, lot 20)
DEFAULT_RECOVERY = 0.3  # per hour, the same run

STEP_GAP = timedelta(minutes=3)  # the next price must be seen this soon, or recovery hides part of the rise
MIN_LOT_SHARE = 0.2  # smaller purchases scale their noise up too much
RECENT_STEPS = 8  # the step grows as a good gets scarce, so only the latest purchases count
MIN_IDLE = timedelta(minutes=10)
MIN_GAP, FLOOR_GAP = 0.05, 0.02  # of resting: the gap needed to start measuring; the least gap an end counts as
STEP_PRIOR, RECOVERY_PRIOR = 1.0, 0.5  # the default's weight: in purchases, in idle hours


@dataclass(frozen=True)
class Seen:
    """A price before the purchase (`units` > 0, the price paid) or as a market read showed it (`units` 0)."""
    at: datetime
    price: float
    volume: int = 0  # trade volume; 0 on a purchase: the one last read
    units: int = 0


@dataclass(frozen=True)
class Fit:
    step: float
    recovery: float
    samples: int


def fit(seen: list[Seen], resting: float) -> Fit:
    """Step and recovery from the reads and purchases of one good at one market, in any order."""
    events = _with_volumes(sorted(seen, key=lambda s: (s.at, s.units > 0)))
    steps, idle = _steps(events)[-RECENT_STEPS:], _recoveries(events, resting)
    step = _shrunk(steps, DEFAULT_STEP, STEP_PRIOR, len(steps))
    recovery = _shrunk(idle, DEFAULT_RECOVERY, RECOVERY_PRIOR, sum(w for _, w in idle))
    return Fit(min(max(step, 0.01), 0.5), min(max(recovery, 0.02), 3.0), len(steps) + len(idle))


def recovery_rate(seen: list[Seen], resting: float) -> tuple[float | None, int, float]:
    """The measured rate alone, no default mixed in (None: no idle stretch), with its stretches and their hours."""
    idle = _recoveries(_with_volumes(sorted(seen, key=lambda s: (s.at, s.units > 0))), resting)
    return (_median(idle) if idle else None), len(idle), sum(hours for _, hours in idle)


def _with_volumes(events: list[Seen]) -> list[Seen]:
    """Each purchase given the trade volume of the read before it; purchases before any read are dropped."""
    volume, filled = 0, []
    for event in events:
        volume = event.volume or volume
        if volume:
            filled.append(Seen(event.at, event.price, volume, event.units))
    return filled


def _steps(events: list[Seen]) -> list[tuple[float, float]]:
    """(rise per full lot, share of a lot bought) for each purchase whose price after was seen soon."""
    steps = []
    for bought, after in zip(events, events[1:]):
        share = bought.units / bought.volume
        if share >= MIN_LOT_SHARE and after.volume == bought.volume and after.at - bought.at <= STEP_GAP:
            steps.append(((after.price / bought.price) ** (1 / share) - 1, share))
    return steps


def _idle_spans(events: list[Seen]) -> list[tuple[Seen, Seen]]:
    """First and last price of each stretch without a purchase of ours or a change of trade volume. A purchase's
    price (that before it) ends its stretch."""
    spans, start, last = [], None, None
    for event in events:
        if start is not None and event.volume != start.volume:
            spans.append((start, last))
            start = None
        start, last = start or event, event
        if event.units:
            spans.append((start, event))
            start = None
    return spans + ([(start, last)] if start is not None else [])


def _recoveries(events: list[Seen], resting: float) -> list[tuple[float, float]]:
    """(rate per hour, hours) for each idle stretch that started well above `resting`."""
    rates = []
    for first, last in _idle_spans(events):
        gap = first.price - resting
        if resting > 0 and gap >= MIN_GAP * resting and last.at - first.at >= MIN_IDLE:
            hours = (last.at - first.at).total_seconds() / 3600
            rates.append((math.log(gap / max(last.price - resting, FLOOR_GAP * resting)) / hours, hours))
    return rates


def _shrunk(samples: list[tuple[float, float]], default: float, prior: float, weight: float) -> float:
    """The weighted median of `samples`, pulled to `default` as if it were `prior` more weight."""
    if not samples:
        return default
    return (_median(samples) * weight + default * prior) / (weight + prior)


def _median(samples: list[tuple[float, float]]) -> float:
    """The weighted median of (value, weight) pairs; the mean of the two middle values on an even split."""
    ordered = sorted(samples)
    half, passed = sum(w for _, w in ordered) / 2, 0.0
    for (value, weight), (following, _) in zip(ordered, [*ordered[1:], ordered[-1]]):
        passed += weight
        if passed >= half - 1e-9:
            return (value + following) / 2 if passed <= half + 1e-9 else value
    return ordered[-1][0]
