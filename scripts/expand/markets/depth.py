"""What each ship of a system would make from its current prices, and whether getting one there earns its cost.

Price impact: every round of a route raises its buy price and lowers its sale by `price_step` a `tradeVolume`, so a
route is worth only the rounds that still pay, within the time its prices take to recover (`recovery_seconds`).
Routes sharing a purchase or a sale (market, good) with a better one are not counted: they move the same prices.
The rounds are then dealt to ships as measured ones are (common/earning/sizing.py)."""
from math import log

from scripts.common.earning import Work, deal, floor_rate
from scripts.common.earning.reset import hours_left
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import IntraRoute
from scripts.expand.markets.look_types import Markets
from scripts.expand.progress import ExpandProgress


def route_work(route: IntraRoute, factor: float, cfg: ExpandConfig) -> list[Work]:
    """The route's paying rounds within one recovery time, each moving the prices for the next."""
    plan, window = route.plan, cfg.recovery_seconds
    seconds = max(1.0, route.cycle_seconds)
    share, key = min(1.0, window / seconds), (plan.good, plan.buy_market, plan.sell_market)
    found = []
    for k in range(max(1, int(window / seconds))):
        bought = (1 + cfg.price_step) ** (k * plan.units / plan.buy_volume)
        sold = (1 - cfg.price_step) ** (k * plan.units / plan.sell_volume)
        profit = (plan.revenue * sold - plan.cost * bought - plan.fuel_cost) * factor
        if profit / seconds * 3600 < floor_rate(cfg):
            break
        found.append(Work(seconds * share, profit * share, key))
    return found


def ship_values(routes: list[IntraRoute], factor: float, cfg: ExpandConfig) -> tuple[float, ...]:
    """Credits/h the 1st, 2nd, ... ship is taken to add; `factor`: measured earnings over planned ones."""
    used, work, counted = set(), [], 0
    for route in sorted(routes, key=lambda r: -r.credits_per_hour):
        leg = route.plan
        ends = {("buy", leg.buy_market, leg.good), ("sell", leg.sell_market, leg.good)}
        if not ends & used and (rounds := route_work(route, factor, cfg)):
            used |= ends
            work += rounds
            counted += 1
    work.sort(key=lambda w: -w.rate)
    return deal(work, cfg.recovery_seconds, cfg.size_busy_share)[:counted]  # no more ships than routes


def discounted(rate: float, cfg: ExpandConfig) -> float:
    """The best route's quote as one ship's rate, while nothing better is known."""
    return min(rate * cfg.trade_quote_factor, cfg.trade_quote_cap)


def paying(values: tuple[float, ...], rate: float) -> int:
    """The leading ships that add at least `rate`."""
    return next((i for i, value in enumerate(values) if value < rate), len(values))


def worth_moving(rate: float, fare: int, jumps: int, progress: ExpandProgress, markets: Markets,
                 cfg: ExpandConfig) -> bool:
    """Over a short stay, less the time the jumps take, the ship earns `move_margin` times their price."""
    hours = min(cfg.move_stay_hours, hours_left(progress.reset_at, markets.look.now)) - jumps * cfg.jump_hours
    return rate * max(0.0, hours) >= cfg.move_margin * fare


def trading_systems(markets: Markets) -> int:
    """Systems with a trade ship now: a pool with ships in it, or an idle hauler."""
    return sum(1 for t in markets.systems.values() if t.spare or (t.pool is not None and t.pool.ships))


def purchase_hours(systems: int) -> float:
    """The most hours a bought trade ship may take to earn its cost back: ln(systems with a trade ship + 2)^2."""
    return log(systems + 2) ** 2


def repays(rate: float, cost: int, jumps: int, progress: ExpandProgress, markets: Markets,
           cfg: ExpandConfig) -> bool:
    """Whether a bought ship earns `cost` back within `purchase_hours`, and before the reset."""
    hours = min(purchase_hours(trading_systems(markets)), hours_left(progress.reset_at, markets.look.now))
    return rate * max(0.0, hours - jumps * cfg.jump_hours) >= cost
