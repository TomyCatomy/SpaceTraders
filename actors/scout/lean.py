"""
Which markets a round leaves out when reading them all would take a probe longer than `reread` (the age its prices
may reach): those least likely to give a profitable trade (`value.py`). Never-read ones are always read, and each
round takes along the market unread longest once that is STARVED_AFTER times `reread`, so none is left for ever.

With refresh tiers (`tiers.py`) a round reads only the markets due against their own target; when those do not all
fit, the ones most overdue against it (age over target) go first.
"""
from datetime import datetime, timedelta
from typing import Any

from actors.scout.assign import _is_marketplace
from actors.scout.probe_state import ScoutProbeState
from actors.scout.split import Coords, rotation_cost
from actors.scout.tiers import Tiers
from actors.scout.value import market_values

STARVED_AFTER = 4
MAX_PACE = 3.0  # how much slower than planned rounds are taken to be, at most


def skipped_markets(s: ScoutProbeState, reader: Any, at: datetime, tiers: Tiers | None = None) -> list[str]:
    """The markets of the share that the round starting at `at` leaves out (without tiers: none while all fit)."""
    coords = _coords(s, reader)
    if s.reread is None or coords is None:
        return []
    budget = s.reread.total_seconds() / s.pace
    if tiers is not None:
        return [m for m in s.markets if m not in _due(s, reader, at, coords, budget, tiers)]
    if rotation_cost(s.markets, coords) <= budget:
        return []
    return [m for m in s.markets if m not in _kept(s, reader, at, coords, budget)]


def round_spacing(s: ScoutProbeState, reader: Any, tiers: Tiers | None = None) -> timedelta:
    """From this round's start to the next's: `refresh`; after a round that left markets out, long enough that it
    reads no more often than full rounds would have (but within `reread`)."""
    coords = _coords(s, reader)
    if not s.skipped or coords is None or tiers is not None:
        return s.refresh
    full = rotation_cost(s.markets, coords) * s.pace
    share = full * (len(s.markets) - len(s.skipped)) / len(s.markets)
    return max(s.refresh, min(s.reread, timedelta(seconds=share)))


def measure_pace(s: ScoutProbeState, reader: Any, now: datetime) -> None:
    """How much longer the round that just ended took than planned (request queues), for the next one's budget."""
    coords = _coords(s, reader)
    done = [m for m in s.markets if m not in s.skipped]
    if s.reread is not None and coords is not None and len(done) > 1:
        took = (now - s.round_started).total_seconds()
        s.pace = min(MAX_PACE, max(1.0, took / rotation_cost(done, coords)))


def _coords(s: ScoutProbeState, reader: Any) -> Coords | None:
    known = reader.waypoints(s.system) if reader is not None else None
    if known is None:
        return None
    coords = {w.symbol: (w.x, w.y) for w in known.value}
    return coords if s.markets and set(s.markets) <= set(coords) else None


def _ages(s: ScoutProbeState, reader: Any, at: datetime) -> dict[str, timedelta]:
    """How old the prices of each market of the share that was ever read are at `at`."""
    return {m: at - view.prices_at for m in s.markets
            if (view := reader.market(m)) is not None and view.prices_at is not None}


def _due(s: ScoutProbeState, reader: Any, at: datetime, coords: Coords, budget: float, tiers: Tiers) -> set[str]:
    ages = _ages(s, reader, at)
    kept = set(s.markets) - set(ages)  # never read: always
    due = [m for m, age in ages.items() if tiers.due(m, age, s.refresh)]
    if rotation_cost([m for m in s.markets if m in kept or m in due], coords) <= budget:
        return kept | set(due)
    for market in sorted(due, key=lambda m: (ages[m] / tiers.target(m), ages[m]), reverse=True):
        if not kept or rotation_cost([m for m in s.markets if m in kept or m == market], coords) <= budget:
            kept.add(market)
    return kept


def _kept(s: ScoutProbeState, reader: Any, at: datetime, coords: Coords, budget: float) -> set[str]:
    ages = _ages(s, reader, at)
    kept = set(s.markets) - set(ages)
    starved = [m for m, age in ages.items() if age >= STARVED_AFTER * s.reread]
    if starved:
        kept.add(max(starved, key=ages.get))
    values = market_values(reader, [w.symbol for w in reader.waypoints(s.system).value if _is_marketplace(w)])
    for market in sorted(set(ages) - kept, key=lambda m: (values[m], ages[m]), reverse=True):
        piece = [m for m in s.markets if m in kept or m == market]
        if not kept or rotation_cost(piece, coords) <= budget:
            kept.add(market)
    return kept
