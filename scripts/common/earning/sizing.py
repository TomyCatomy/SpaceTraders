"""How many trade ships pay, from the pool's completed trade rounds alone (no cap): the rounds of the window, best
credits per hour first, are dealt out to ships, each trading `size_busy_share` of the time. What a ship's share of
them earns per hour is what that ship adds."""
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from scripts.common.api.game import TradeRound
from scripts.common.earning.settings import EarnSettings

HOUR = 3600.0


@dataclass(frozen=True)
class Work:
    """The part of a round inside the window."""
    seconds: float
    profit: float
    route: tuple

    @property
    def rate(self) -> float:
        return self.profit / self.seconds * HOUR


@dataclass(frozen=True)
class Sizing:
    values: tuple[float, ...]  # credits/h the 1st, 2nd, ... ship adds
    grow: int  # ships that each add well over the floor (one more is worth it up to here)
    keep: int  # ships that each add at least near the floor (beyond here one leaves)
    busy_share: float  # of the pool's ship time spent on rounds
    per_busy_hour: float
    tiny_share: float  # of that time spent on rounds earning under the floor
    routes: int  # distinct routes earning at least the floor
    rounds: int

    def marginal(self, ships: int) -> float:
        """What a ship on top of `ships` would add per hour."""
        return self.values[ships] if ships < len(self.values) else 0.0


def floor_rate(cfg: EarnSettings) -> float:
    return cfg.drone_rate if cfg.size_floor is None else cfg.size_floor


def measure(rounds: list[TradeRound], now: datetime, ships: int, cfg: EarnSettings,
            elsewhere: float = 0.0) -> Sizing | None:
    """`elsewhere`: what a ship would make at other work (a transport: haul.py), the floor if above it. None while
    the window holds too little to judge (`size_min_rounds`, `min_rate_span`)."""
    since = now - timedelta(seconds=cfg.size_window)
    done = [r for r in rounds if r.finished_at is not None and r.finished_at > since]
    if len(done) < cfg.size_min_rounds or ships <= 0:
        return None
    span = min(cfg.size_window, (now - min(r.started_at for r in done)).total_seconds())
    if span < cfg.min_rate_span:
        return None
    work = sorted((_work(r, since) for r in done), key=lambda w: -w.rate)
    values = _deal(work, span, cfg.size_busy_share)
    floor, busy = max(floor_rate(cfg), elsewhere), sum(w.seconds for w in work)
    worth = [w for w in work if w.rate >= floor]
    return Sizing(values, _paying(values, work, floor * (1 + cfg.size_band)),
                  _paying(values, work, floor * (1 - cfg.size_band)), busy / (ships * span),
                  sum(w.profit for w in work) / busy * HOUR, 1 - sum(w.seconds for w in worth) / busy,
                  len({w.route for w in worth}), len(done))


def _work(r: TradeRound, since: datetime) -> Work:
    whole = max(1.0, (r.finished_at - r.started_at).total_seconds())
    inside = max(1.0, (r.finished_at - max(since, r.started_at)).total_seconds())
    inputs = json.loads(r.inputs or "{}")
    route = tuple(inputs.get(k) for k in ("good", "buy_market", "sell_market"))
    return Work(inside, (r.actual or 0) * inside / whole, route)


def _deal(work: list[Work], span: float, busy_share: float) -> tuple[float, ...]:
    """Fill one ship's trading seconds after another with the work, best first; each ship's credits per hour."""
    room = span * busy_share
    values, left, profit = [], room, 0.0
    for item in work:
        seconds = item.seconds
        while seconds > 0:
            part = min(seconds, left)
            seconds, left, profit = seconds - part, left - part, profit + item.profit * part / item.seconds
            if left <= 0:
                values.append(profit / span * HOUR)
                left, profit = room, 0.0
    if left < room:
        values.append(profit / span * HOUR)
    return tuple(values)


def _paying(values: tuple[float, ...], work: list[Work], rate: float) -> int:
    """The leading ships that add at least `rate`, no more than there are routes earning it, and at least one (a pool
    with no ship measures nothing)."""
    count = next((i for i, value in enumerate(values) if value < rate), len(values))
    return max(1, min(count, len({w.route for w in work if w.rate >= rate})))
