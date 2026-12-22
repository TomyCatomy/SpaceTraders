"""TradeRate from the ledger: what one cargo ship of the trade pool realizes per hour of its own trade cycles."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from runtime.cache.reader_ledger import LedgerEntry
from scripts.startup.rates.model import TradeRate

POOL_KIND = "multi_ship"  # the trade pool's actor kind; a ship lent out is written under its borrower's kind
WINDOW = timedelta(hours=2)
MIN_SHIP_SECONDS = 1800.0  # less measured ship time than this says nothing
MIN_OWN_SECONDS = 900.0  # ... and less than this of one ship does not make it the least profitable


@dataclass
class _Cycles:
    """One ship's timeline: the net and duration of every trade cycle that lies wholly inside what was seen."""
    start: datetime | None = None  # where the open cycle began; None: not anchored yet
    first_sell: datetime | None = None  # the latest sale of a cycle whose beginning was not seen
    pending: int = 0  # net of the open cycle so far
    net: int = 0
    seconds: float = 0.0
    count: int = 0

    def add(self, entry: LedgerEntry) -> None:
        if entry.actor_kind != POOL_KIND:  # lent out: drop the open cycle, the next starts from here
            self.start, self.pending = entry.at, 0
        elif entry.kind == "SELL" and entry.good != "FUEL":
            self._sold(entry)
        else:
            self.start = self.start or self.first_sell
            if self.start is not None:
                self.pending += entry.amount

    def _sold(self, entry: LedgerEntry) -> None:
        if self.start is None:  # bought before the window: not counted
            self.first_sell = entry.at
            return
        self.count += self.pending != 0  # further lots of one sale are one cycle
        self.net += self.pending + entry.amount
        self.seconds += (entry.at - self.start).total_seconds()
        self.start, self.pending = entry.at, 0


def _least(ships: dict[str, _Cycles], members: list[str] | None) -> float | None:
    """The lowest rate among the pool's ships (`members`; None: all seen) with enough time of their own."""
    own = [s.net / s.seconds * 3600 for name, s in ships.items()
           if (members is None or name in members) and s.count and s.seconds >= MIN_OWN_SECONDS]
    return min(own, default=None)


def estimate_trade(entries: list[LedgerEntry], pool_size: int, members: list[str] | None = None) -> TradeRate | None:
    """
    `entries`: every movement of the window, any order. A cycle runs from the ship's previous sale (or its last
    movement for someone else) to its next sale, so waiting and flying empty count, while goods still aboard and a
    cycle cut by the window's start do not. None without a finished cycle or enough ship time.
    """
    ships: dict[str, _Cycles] = {}
    for entry in sorted(entries, key=lambda e: e.at):
        if entry.ship is not None:
            ships.setdefault(entry.ship, _Cycles()).add(entry)
    seconds = sum(s.seconds for s in ships.values())
    count = sum(s.count for s in ships.values())
    if pool_size <= 0 or not count or seconds < MIN_SHIP_SECONDS:
        return None
    return TradeRate(per_ship_hour=sum(s.net for s in ships.values()) / seconds * 3600, ships=pool_size,
                     samples=count, least_ship_hour=_least(ships, members))


def trade_rate(reader, pool_size: int, now: datetime, window: timedelta = WINDOW,
               members: list[str] | None = None) -> TradeRate | None:
    """The trade pool's measured rate over the last `window`; `reader` is a CacheReader."""
    return estimate_trade(reader.ledger(now - window, limit=None), pool_size, members)
