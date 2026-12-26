"""Refresh tiers: the age each market's prices may reach (pure). Whoever holds them says so with
`BaseState.refresh_tiers` (the exploration, from its `market_ages`); none running: every market is as good as any."""
from datetime import timedelta
from typing import Any, NamedTuple

# A round skips a market only while it would still be within its target at the round after next's start, with this
# much of the interval between rounds to spare for where in the round it is read.
DUE_SHARE = 1.25


class Tiers(NamedTuple):
    default: float  # seconds: the target of a market not listed
    ages: dict[str, float]  # market -> its target, seconds

    def target(self, market: str) -> timedelta:
        return timedelta(seconds=self.ages.get(market, self.default))

    def due(self, market: str, age: timedelta, every: timedelta) -> bool:
        """Whether a round starting now, the next one `every` later, must read a market this old."""
        return age + every * DUE_SHARE >= self.target(market)

    def weight(self, market: str, every: timedelta) -> float:
        """The share of the rounds that read it (rounds `every` apart)."""
        return 1 / max(1, int(self.target(market) / every - DUE_SHARE) + 1)


def tiers_of(supervisor: Any) -> Tiers | None:
    """The tiers a running actor sets (the exploration's), or None."""
    running = [] if supervisor is None else supervisor.running()
    return next((found for state in running if (found := state.refresh_tiers()) is not None), None)
