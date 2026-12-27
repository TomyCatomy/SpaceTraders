"""Fitting `Penalty` to finished trips: least squares of the share short, weighted by expected profit, slopes not
negative (one that comes out so is left out) and every number held within bounds."""
from datetime import datetime

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.penalty import Penalty, features, weighted_age
from scripts.common.haul.record import Haul

SLOPES = (1.5, 1.0, 0.3)  # the most per hour of duration, per million over `BIG`, per hour of price age
BASE = 0.3  # the intercept is within this of 0
SHORT = (-1.0, 1.2)  # one trip's share short counts within this
Row = tuple[tuple[float, float, float], float, float]  # features, share short, weight


def fit(hauls: list[Haul], cfg: HaulConfig) -> Penalty | None:
    """From the newest `penalty_window` trips since `penalty_since`; None: off, or under `penalty_min_trips`."""
    if not cfg.penalty:
        return None
    since = datetime.fromisoformat(cfg.penalty_since) if cfg.penalty_since else None
    rows = [r for h in hauls if (since is None or h.finished_at >= since) and (r := _row(h))]
    rows = rows[-cfg.penalty_window:]
    if len(rows) < max(cfg.penalty_min_trips, 4):
        return None
    used = [0, 1, 2]
    while True:
        solved = _solve(rows, used)
        kept = [i for i, c in zip(used, solved[1:]) if c > 0]
        if len(kept) == len(used):
            break
        used = kept
    slopes = [0.0, 0.0, 0.0]
    for i, c in zip(used, solved[1:]):
        slopes[i] = round(min(SLOPES[i], c), 4)
    base = round(min(BASE, max(-BASE, solved[0])), 4)
    return Penalty(base=base, per_hour=slopes[0], per_million=slopes[1], per_age_hour=slopes[2],
                   cap=cfg.penalty_max, trips=len(rows))


def _row(haul: Haul) -> Row | None:
    """A trip bought as planned (a leftover lot or a haul joined by a further purchase has no plan to fit)."""
    plan = haul.plan
    if haul.leftover or plan is None or haul.traded is None or haul.expected <= 0:
        return None
    lots = [(g.units * g.buy, g.arrive_age if g.arrive_age is not None else g.buy_age + plan.seconds / 2)
            for g in plan.goods.values() if g.buy is not None and g.buy_age is not None]
    short = (haul.expected - haul.actual) / haul.expected
    x = features(plan.seconds, haul.expected, weighted_age(lots))
    return x, min(SHORT[1], max(SHORT[0], short)), float(haul.expected)


def _solve(rows: list[Row], used: list[int]) -> list[float]:
    """[intercept, slope of each of `used`]: the normal equations, by elimination."""
    xs = [[1.0, *(x[i] for i in used)] for x, _, _ in rows]
    n = len(used) + 1
    a = [[sum(w * v[i] * v[j] for v, (_, _, w) in zip(xs, rows)) for j in range(n)]
         + [sum(w * v[i] * y for v, (_, y, w) in zip(xs, rows))] for i in range(n)]
    total = a[0][0]
    for i in range(1, n):
        a[i][i] += total * 1e-9  # a feature that never varies has no slope, not no solution
    for i in range(n):
        for j in range(i + 1, n):
            f = a[j][i] / a[i][i]
            a[j] = [p - f * q for p, q in zip(a[j], a[i])]
    found = [0.0] * n
    for i in reversed(range(n)):
        found[i] = (a[i][n] - sum(a[i][j] * found[j] for j in range(i + 1, n))) / a[i][i]
    return found
