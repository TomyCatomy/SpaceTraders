"""One gate material's market inside a simulation: its price, what is still needed, and feeding."""
import math

from scripts.startup.rates import FeedRate, MarketRate


class Market:
    def __init__(self, rate: MarketRate, need: int, feed: FeedRate | None):
        self.good = rate.good
        self.left = need
        self.price = float(rate.price)
        self.resting = rate.resting
        self.lot = max(1, rate.lot)
        self.step = rate.step
        self.recovery = rate.recovery
        self.gain = feed.recovery_gain if feed else 0.0
        self.input_cost = feed.cost_per_unit if feed else 0.0

    def next_lot(self) -> tuple[int, int]:
        """Units and credits of the next purchase."""
        units = min(self.lot, self.left)
        return units, math.ceil(units * self.price)

    def buy(self, units: int) -> None:
        self.left -= units
        self.price *= 1 + self.step * units / self.lot

    def recover(self, hours: float, inputs_per_hour: float) -> None:
        rate = self.recovery + self.gain * inputs_per_hour / 100
        self.price = self.resting + (self.price - self.resting) * math.exp(-rate * hours)
