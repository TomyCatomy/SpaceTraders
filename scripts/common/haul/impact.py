"""How our own trades move prices, and how they recover.

A transaction of `tradeVolume` units moves a price by a step (fitted from our ledger: buying 6-9 %, selling 2.5 %) and
the move decays with a half-life (about 75 min). A price read at `at` already carries the trades made before it, so
the price expected at `when` is the read one with the move at `at` taken out and the move at `when` put in. Planned
trades of other ships count as flows too: that keeps the ships off each other's markets."""
from collections.abc import Iterable

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.model import Flow, Quote

MAX_MOVE = 0.6


class Impact:
    def __init__(self, cfg: HaulConfig, flows: Iterable[Flow] = ()):
        self.cfg = cfg
        self._flows: dict[tuple[str, str, str], list[Flow]] = {}
        self.add(flows)

    def add(self, flows: Iterable[Flow]) -> None:
        for f in flows:
            self._flows.setdefault((f.market, f.good, f.side), []).append(f)

    def plus(self, flows: Iterable[Flow]) -> "Impact":
        other = Impact(self.cfg)
        other._flows = {k: list(v) for k, v in self._flows.items()}
        other.add(flows)
        return other

    def step(self, side: str, volume: int) -> float:
        cfg = self.cfg
        if side == "S":
            return cfg.sell_step
        return cfg.buy_step_small if volume <= 20 else cfg.buy_step_mid if volume <= 60 else cfg.buy_step

    def _move(self, q: Quote, side: str, when: float, seen_only: bool) -> float:
        total = 0.0
        for f in self._flows.get((q.market, q.good, side), ()):
            if not seen_only or (not f.planned and f.at <= when):
                decay = 0.5 ** (max(0.0, when - f.at) / self.cfg.half_life)
                total += self.step(side, q.volume) * f.units / max(1, q.volume) * decay
        return min(MAX_MOVE, total)

    def buy_price(self, q: Quote, when: float) -> float:
        age = max(0.0, when - q.at) / 3600
        move = (1 + self._move(q, "B", when, False)) / (1 + self._move(q, "B", q.at, True))
        return q.buy * move * (1 + self.cfg.age_haircut * age)

    def sell_price(self, q: Quote, when: float) -> float:
        age = max(0.0, when - q.at) / 3600
        move = (1 - self._move(q, "S", when, False)) / (1 - self._move(q, "S", q.at, True))
        return q.sell * move * max(0.5, 1 - self.cfg.age_haircut * age)
