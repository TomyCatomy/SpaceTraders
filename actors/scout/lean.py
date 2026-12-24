"""
Which markets a round leaves out when reading them all would take a probe longer than `reread` (the age its prices
may reach): those least likely to give a profitable trade (`value.py`). Never-read ones are always read, and each
round takes along the market unread longest once that is STARVED_AFTER times `reread`, so none is left for ever.
"""
from datetime import datetime, timedelta
from typing import Any

from actors.scout.assign import _is_marketplace
from actors.scout.probe_state import ScoutProbeState
from actors.scout.split import Coords, rotation_cost
from actors.scout.value import market_values

STARVED_AFTER = 4
MAX_PACE = 3.0  # how much slower than planned rounds are taken to be, at most


def skipped_markets(s: ScoutProbeState, reader: Any, at: datetime) -> list[str]:
    """The markets of the share that the round starting at `at` leaves out (none while all fit)."""
    coords = _coords(s, reader)
    if s.reread is None or coords is None:
        return []
    budget = s.reread.total_seconds() / s.pace
    if rotation_cost(s.markets, coords) <= budget:
        return []
    return [m for m in s.markets if m not in _kept(s, reader, at, coords, budget)]


def round_spacing(s: ScoutProbeState, reader: Any) -> timedelta:
    """From this round's start to the next's: `refresh`; after a round that left markets out, long enough that it
    reads no more often than full rounds would have (but within `reread`)."""
    coords = _coords(s, reader)
    if not s.skipped or coords is None:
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


def _kept(s: ScoutProbeState, reader: Any, at: datetime, coords: Coords, budget: float) -> set[str]:
    ages = {m: at - view.prices_at for m in s.markets
            if (view := reader.market(m)) is not None and view.prices_at is not None}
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
