"""
Expected credits per hour of one extractor at each ranked site (pure), for sending extractors where it pays most.

credits/hour = kept value per unit x units per extraction x 3600 / cooldown seconds. The kept value per unit is the
site's expected net value per unit hauled (rank.py: surveys weighted by size, gases at equal shares), with the goods
the extractor would jettison (worth less than `share` x the site's best good: DEFAULT_MIN_VALUE_SHARE) counted at 0.
Units per extraction: per extracting mount its strength + 1 (Mining Laser I, strength 3, kept 3-5 units live; siphons
unchecked), or `yield_units` when given. Cooldown: the extractor's own last cooldown if the cache has one (an
extraction's), else DEFAULT_COOLDOWN. Hauling is in the values (a transport's time and fuel per unit), so this is net
of hauling but not of the extractor's own setup trip (`trip_seconds`, shown per site).
"""
from dataclasses import replace
from datetime import datetime
from typing import Any

from actors.extract import SIPHON, extractor_mounts, survey_value, weighted_value
from actors.extraction.rank import SIPHON_GOODS, SiteRank

DEFAULT_COOLDOWN = 70  # seconds per extraction: a guess (laser I / siphon I drones) until a ship's own is cached
DEFAULT_YIELD = 4  # units per extraction without a ship to estimate it from (Mining Laser I live: 3-5)


def extractor_yield(ship: Any, mode: str) -> float:
    """Units one extraction yields, from the extracting mounts' strength (strength + 1 each)."""
    mounts = [m for m in ship.mounts if m.symbol in extractor_mounts(ship.mounts, mode)]
    return float(sum((m.strength or 0) + 1 for m in mounts)) or DEFAULT_YIELD


def extractor_cooldown(ship: Any) -> float:
    total = ship.cooldown.totalSeconds if ship.cooldown is not None else 0
    return float(total) if total and total > 0 else DEFAULT_COOLDOWN


def with_earnings(reader: Any, ranks: list[SiteRank], now: datetime, share: float, yield_units: float | None = None,
                  cooldown: float | None = None, extractor: Any | None = None) -> list[SiteRank]:
    """`ranks` with `credits_per_hour` per extractor (and its inputs), best first; unreachable sites last."""
    out = [_earning(reader, r, now, share, yield_units, cooldown, extractor) for r in ranks]
    return sorted(out, key=lambda r: (r.reachable is False, r.credits_per_hour is None, -(r.credits_per_hour or 0),
                                      r.waypoint))


def _earning(reader: Any, r: SiteRank, now: datetime, share: float, yield_units: float | None,
             cooldown: float | None, extractor: Any | None) -> SiteRank:
    floor = share * max(r.values.values(), default=0.0)
    kept = {g: (v if v >= floor else 0.0) for g, v in r.values.items()}
    if r.mode == SIPHON:
        unit = survey_value(list(SIPHON_GOODS), kept)
    else:
        views = reader.surveys(waypoint=r.waypoint, valid_at=now)
        unit = weighted_value(views, kept) if views else None
    units = yield_units or (extractor_yield(extractor, r.mode) if extractor is not None else DEFAULT_YIELD)
    seconds = cooldown or (extractor_cooldown(extractor) if extractor is not None else DEFAULT_COOLDOWN)
    per_hour = None if unit is None else round(unit * units * 3600 / seconds, 1)
    return replace(r, min_value=round(floor, 2), kept_value_per_unit=None if unit is None else round(unit, 2),
                   yield_units=units, cooldown_seconds=seconds, credits_per_hour=per_hour)
