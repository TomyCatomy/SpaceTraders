"""Yield rates: each extractor's kept units per second, measured from its own latest cycles (pure)."""
from typing import Any

from actors.extract import yield_guess
from actors.extraction.site import SiteSpec

RATE_SAMPLES = 5  # cycles per extractor the rate is measured over
# Units per second an extractor is assumed to keep before any cycle of its own is measured: conservative (72/h; a
# Mining Laser I drone kept 3-5 units per ~70 s live, about 200/h), so a transport leaves late rather than early.
DEFAULT_RATE = 0.02


def sample_of(node: Any) -> list[float] | None:
    """[kept units, seconds extracting] of a finished ExtractCargo node: from its first extraction to the end of the
    last cooldown. None if it did not extract."""
    if not node.extractions or node.first_extract_at is None or node.cooldown_until is None:
        return None
    seconds = (node.cooldown_until - node.first_extract_at).total_seconds()
    return [float(node.kept_units()), seconds] if seconds > 0 else None


def add_sample(rates: dict[str, list[list[float]]], ship: str, sample: list[float] | None) -> None:
    if sample is not None:
        rates[ship] = [*rates.get(ship, []), sample][-RATE_SAMPLES:]


def rate_of(rates: dict[str, list[list[float]]], ship: str) -> float:
    """Kept units per second over the extractor's latest cycles, else DEFAULT_RATE."""
    samples = rates.get(ship) or []
    seconds = sum(s for _, s in samples)
    return sum(u for u, _ in samples) / seconds if seconds > 0 else DEFAULT_RATE


def site_rate(rates: dict[str, list[list[float]]], site: SiteSpec, active: set[str] | None = None) -> float:
    """Kept units per second of the site's extractors (only those in `active`, if given)."""
    return sum(rate_of(rates, e) for e in site.extractors if active is None or e in active)


def note_guess(s, symbol: str, ship) -> None:
    """An extractor's guessed yield per extraction (from its mounts, at most its hold), until one has been seen."""
    mode = next((x.mode for x in s.sites if symbol in x.extractors), None)
    if mode is not None:
        s.guess[symbol] = min(yield_guess(ship.mounts, mode), ship.cargo.capacity)
