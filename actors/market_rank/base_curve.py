"""The weight a rank earns: the read target intervals (pure)."""
from actors.market_rank.weights import RankWeights


def curve(rank: float, w: RankWeights) -> float:
    """The weight at `rank` (0 .. 1, the share of markets below), exponential: 1 at the top, `best_interval /
    median_interval` at the median, its square at 0. The market's read target is `best_interval / weight`."""
    return (w.best_interval / w.median_interval) ** (2 * (1 - rank))
