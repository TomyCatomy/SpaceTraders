"""The planner's cost: by time (the default) or by credits, with a value of time and a fuel price."""
from dataclasses import dataclass

from actors.routing.formulas import FUEL_UNIT

DEFAULT_FUEL_PRICE = 100  # credits per market unit of FUEL (FUEL_UNIT tank units) when no FUEL price is known


Cost = tuple[int, float, int, int, int]  # (DRIFT seconds, seconds or credits, refuels, refuels from cargo, hops)


ZERO: Cost = (0, 0, 0, 0, 0)


@dataclass(frozen=True)
class CostModel:
    """
    How a hop adds to a route's `Cost`. Without `time_value` the second component is flight seconds; with it
    (credits per second), credits: `seconds * time_value + burned tank units * fuel_price / FUEL_UNIT`. Only fuel
    burned counts (FUEL bought into the tank or the hold and not burned is still there to use). Every component is
    a sum of non-negative per-hop terms that depend only on the hop (its distance, mode and how the ship left), so
    the search's dominance pruning stays exact.
    """
    time_value: float | None = None  # credits per second; None: rank by seconds
    fuel_price: float = DEFAULT_FUEL_PRICE  # credits per market unit of FUEL

    def __post_init__(self) -> None:
        if self.time_value is not None and (self.time_value < 0 or self.fuel_price < 0):
            raise ValueError(f"time_value ({self.time_value}) and fuel_price ({self.fuel_price}) must be >= 0")

    def value(self, seconds: int, fuel: int) -> float:
        """The second component of a hop of `seconds` that burns `fuel` tank units."""
        if self.time_value is None:
            return seconds
        return seconds * self.time_value + fuel * self.fuel_price / FUEL_UNIT

    def added(self, cost: Cost, mode: str, seconds: int, fuel: int, refuel: bool, from_cargo: bool) -> Cost:
        drift = seconds if mode == "DRIFT" else 0
        return (cost[0] + drift, cost[1] + self.value(seconds, fuel), cost[2] + refuel + from_cargo,
                cost[3] + from_cargo, cost[4] + 1)
