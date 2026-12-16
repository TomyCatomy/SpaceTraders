"""One drone's credits per hour from the extraction operation's own cycle model (pure).

A drone that sells on the spot works in cycles: extract until the hold cannot take another yield (`extractions` x
`yield_units`, one cooldown each), then sell what it kept at the spot market, each good in lots of that market's
`tradeVolume` with the price falling `PRICE_STEP` per lot (our own impact, the sale route's `sale_revenue`). The sale
overlaps the cooldown that follows the last extraction; only what takes longer (the stop and a flight there and back,
`STOP_SECONDS`) holds the next cycle back. Goods no spot market buys are jettisoned: they fill the hold, earn nothing.
A rate measured from our own extraction (units per second) replaces the cycle's units per second, not its price.
"""
from dataclasses import dataclass
from typing import Any

from actors.extract.value import SIZE_WEIGHT
from actors.extraction import SIPHON_GOODS
from actors.routing import travel_seconds
from actors.sell.route import STOP_SECONDS, sale_revenue
from actors.trade import PRICE_STEP

DEFAULT_HOLD = 15  # a drone's hold without a cached one (SHIP_SIPHON_DRONE, SHIP_MINING_DRONE)
DEFAULT_SPEED = 10


@dataclass(frozen=True)
class Spot:
    """A good's price at a spot market."""
    price: int
    volume: int
    distance: float = 0.0


@dataclass(frozen=True)
class Cycle:
    units: int  # kept in one hold-full (all goods, jettisoned ones too)
    seconds: float
    revenue: int
    credits_per_hour: float
    units_per_hour: float


def spot_cycle(shares: dict[str, float], spots: dict[str, Spot], yield_units: float, cooldown: float,
               hold: int = DEFAULT_HOLD, speed: int = DEFAULT_SPEED, rate: float | None = None,
               price_step: float = PRICE_STEP) -> Cycle:
    """`shares`: good -> fraction of the units extracted; `spots`: good -> where it sells best on the spot; `rate`:
    measured kept units per second while extracting (None: yield per cooldown)."""
    extractions = max(1, int(hold // max(yield_units, 1)))
    units = round(extractions * yield_units)
    revenue = sum(sale_revenue(round(units * share), s.price, s.volume, price_step)
                  for good, share in shares.items() if (s := spots.get(good)) is not None)
    per_unit_seconds = (1 / rate) if rate else cooldown / max(yield_units, 1)
    fill = units * per_unit_seconds
    stop = STOP_SECONDS + 2 * max((travel_seconds(s.distance, speed) for s in spots.values() if s.distance > 0),
                                  default=0)
    seconds = fill + max(0.0, stop - cooldown)
    return Cycle(units, round(seconds, 1), revenue, round(revenue * 3600 / seconds, 1),
                 round(units * 3600 / seconds, 1))


def hauled_factor(shares: dict[str, float], spots: dict[str, Spot], lot: int,
                  price_step: float = PRICE_STEP) -> float:
    """The share of the quoted prices a transport's lot of `lot` units keeps once its own sale has moved them."""
    quoted = earned = 0.0
    for good, share in shares.items():
        s = spots.get(good)
        if s is not None and round(lot * share) > 0:
            units = round(lot * share)
            quoted += units * s.price
            earned += sale_revenue(units, s.price, s.volume, price_step)
    return earned / quoted if quoted else 1.0


def deposit_shares(siphon: bool, views: list[Any]) -> dict[str, float]:
    """good -> fraction of the units extracted: gases at equal shares, an asteroid's by its valid surveys (each
    weighted by its size, deposits equally likely)."""
    if siphon:
        return {g: 1 / len(SIPHON_GOODS) for g in SIPHON_GOODS}
    weight = sum(SIZE_WEIGHT.get(v.size, 1) for v in views) or 1
    shares: dict[str, float] = {}
    for v in views:
        for d in v.deposits:
            shares[d] = shares.get(d, 0.0) + SIZE_WEIGHT.get(v.size, 1) / len(v.deposits) / weight
    return shares


def best_spots(prices: list, markets: dict[str, float] | None, goods: dict[str, float]) -> dict[str, Spot]:
    """good -> its best known price with that market's tradeVolume and distance (`markets`: market -> distance;
    None: any market of the system)."""
    best: dict[str, Spot] = {}
    for q in prices:
        if q.good not in goods or (markets is not None and q.market not in markets):
            continue
        if q.sell_price > (best[q.good].price if q.good in best else 0):
            best[q.good] = Spot(q.sell_price, q.trade_volume, (markets or {}).get(q.market, 0.0))
    return best
