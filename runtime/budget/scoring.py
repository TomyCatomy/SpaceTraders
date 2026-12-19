"""A ship purchase's score: expected net credits per hour per credit of price (higher is first in the ranking).

The rate is measured where it can be, from the earnings ledger, and documented fallbacks otherwise, tried in order:
1. the net per hour per ship of the ledger actor kind the ship is bought for (`for_kind`: the job of a `then`),
   over the last RATE_WINDOW, when at least MIN_ENTRIES entries and one ship back it;
2. the same over every ship of the fleet;
3. DEFAULT_RATE_PER_HOUR (kinds.py).
The note says which one was used, so HQ shows it.
"""
from datetime import datetime, timedelta

from runtime.budget.kinds import DEFAULT_RATE_PER_HOUR

RATE_WINDOW = timedelta(hours=6)
MIN_ENTRIES = 5  # fewer ledger entries than this measure nothing yet


def measured_rate(entries: list, now: datetime, kind: str | None = None) -> float | None:
    """Net credits per hour per ship of `entries` (LedgerEntry; of actor kind `kind`, if given), or None."""
    used = [e for e in entries if e.ship is not None and (kind is None or e.actor_kind == kind)]
    if len(used) < MIN_ENTRIES:
        return None
    hours = max((now - min(e.at for e in used)).total_seconds() / 3600, 1 / 6)
    return sum(e.amount for e in used) / hours / len({e.ship for e in used})


def ship_score(reader, now: datetime, price: int, for_kind: str | None = None) -> tuple[float, str]:
    """(score, note) of buying a ship at `price`."""
    entries = reader.ledger(now - RATE_WINDOW, limit=None) if hasattr(reader, "ledger") else []
    tries = [(for_kind, f"measured for {for_kind}")] if for_kind else []
    for kind, label in [*tries, (None, "measured fleet-wide")]:
        rate = measured_rate(entries, now, kind)
        if rate is not None and rate > 0:
            return rate / max(price, 1), f"{rate:.0f} credits/h {label}"
    return DEFAULT_RATE_PER_HOUR / max(price, 1), f"{DEFAULT_RATE_PER_HOUR:.0f} credits/h assumed"
