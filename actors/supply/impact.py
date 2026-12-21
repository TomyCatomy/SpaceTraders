"""How far our own buying moves a price: how many units a market sells us before its price passes a limit.

Each purchase of `tradeVolume` units raises a market's price by some step, and scarce goods climb fastest (FAB_MATS
at one export market, live: +4 % per lot while its supply was HIGH, +12 % and more once SCARCE). A planner that sends
every idle ship after such a good sends ships that arrive to a price above their limit and buy nothing. So it plans
at most `units_under(...)` units per market and good, at the step our own recent purchases there showed
(`observed_step`), never below DEFAULT_STEP.
"""
import math
from datetime import datetime, timedelta
from typing import Any

DEFAULT_STEP = 0.05  # assumed price move per lot without a better measure (as actors/trade/quotes.py PRICE_STEP)
PAIR_GAP = timedelta(minutes=15)  # consecutive purchases further apart than this measure recovery, not our impact
PAIRS = 3  # the step is the largest of the last this many measured
IMPACT_MEMORY = timedelta(hours=6)  # purchases this recent measure how fast a price climbs


def observed_step(reader: Any, market: str, good: str, volume: int, since: datetime) -> float:
    """The price step per lot of `volume` units that our purchases of `good` at `market` since `since` showed: the
    largest over the last PAIRS consecutive pairs; DEFAULT_STEP if larger or nothing was measured."""
    if volume <= 0:
        return DEFAULT_STEP
    lots = _lots(reader, market, good, since)
    steps = [(after / before) ** (volume / units) - 1
             for (at, before, units), (later, after, _) in zip(lots, lots[1:]) if later - at <= PAIR_GAP]
    return max([DEFAULT_STEP, *steps[-PAIRS:]])


def price_now(reader: Any, market: str, good: str, price: int, seen_at: datetime, step: float, volume: int,
              since: datetime) -> float:
    """The purchase price of `good` at `market` known as `price` since `seen_at`, lifted by our last purchase there if
    that is what it shows: a purchase records the price it paid, not the price its lot left."""
    lots = _lots(reader, market, good, since)
    if not lots or lots[-1][0] < seen_at or volume <= 0:
        return price
    _, paid, units = lots[-1]
    return paid * (1 + step) ** (units / volume)


def _lots(reader: Any, market: str, good: str, since: datetime) -> list[tuple[datetime, float, int]]:
    """Our purchases of `good` at `market` since `since`, oldest first: (at, unit price, units)."""
    if reader is None or not hasattr(reader, "ledger"):
        return []
    return [(e.at, -e.amount / e.units, e.units) for e in reversed(reader.ledger(since, limit=None))
            if e.kind == "PURCHASE" and e.waypoint == market and e.good == good and e.units > 0 and e.amount < 0]


def units_under(price: float, limit: int, step: float, volume: int) -> int:
    """Units a market selling at `price` sells us, `volume` a lot, while the price before each lot is at most `limit`
    (BuyGood's `stop_above` check) and every lot raises it by `step`."""
    if price > limit or volume <= 0:
        return 0
    if step <= 0:
        return math.inf  # type: ignore[return-value]
    return (math.floor(math.log(limit / price) / math.log(1 + step) + 1e-9) + 1) * volume
