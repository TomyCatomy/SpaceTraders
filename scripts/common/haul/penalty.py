"""The share of a purchase leg's expected profit that does not come in, by what is known when it is chosen.

Measured on 436 live trips (2026-12-27 10:37-21:00): the whole shortfall (18 % of expected) sat on the third of the
trips where another agent traded the good at the buy or sale market between our price read and our trade; the others
made 1.00 of expected. Who will get there first is not known, but the chance grows with the leg's length, the age of
its buy price on arrival and its size, so the share is a line in those three, refitted on finished trips (refit.py)."""
from pydantic import BaseModel

HOUR = 3600.0
BIG = 300_000  # expected profit above this is what the size term counts, in millions
OLDEST = 6.0  # hours a price age counts at most


class Penalty(BaseModel):
    base: float
    per_hour: float  # of the leg's duration
    per_million: float  # of expected profit above `BIG`
    per_age_hour: float  # of the buy prices' age on arrival
    cap: float
    trips: int  # the sample it was fitted on

    def share(self, seconds: float, profit: float, age: float) -> float:
        """`age`: seconds old the buy price is on arrival."""
        x = features(seconds, profit, age)
        found = self.base + sum(c * v for c, v in zip((self.per_hour, self.per_million, self.per_age_hour), x))
        return min(self.cap, max(0.0, found))


def features(seconds: float, profit: float, age: float) -> tuple[float, float, float]:
    return seconds / HOUR, max(0.0, profit - BIG) / 1e6, min(OLDEST, max(0.0, age) / HOUR)


def weighted_age(lots: list[tuple[float, float]]) -> float:
    """The age of (cost, age) lots, weighted by cost."""
    total = sum(cost for cost, _ in lots)
    return sum(cost * age for cost, age in lots) / total if total else 0.0
