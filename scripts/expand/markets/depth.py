"""How many ships a system's prices support before its pool is measured, and whether one more earns its cost.

Price impact: a ship repeating a route keeps moving its two prices, so a further ship is only counted for a route
that shares neither its buy nor its sale (market, good) with a better one, at the same discount as a first ship's."""
from scripts.common.earning import floor_rate
from scripts.common.earning.reset import hours_left
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq, IntraRoute
from scripts.expand.markets.look import Markets, SystemTrade, haulers
from scripts.expand.progress import ExpandProgress


def discounted(rate: float, cfg: ExpandConfig) -> float:
    return min(rate * cfg.trade_quote_factor, cfg.trade_quote_cap)


def independent(routes: list[IntraRoute], cfg: ExpandConfig) -> list[float]:
    """What the 1st, 2nd, ... ship is taken to make, while it is worth a ship."""
    used, rates = set(), []
    for route in sorted(routes, key=lambda r: -r.credits_per_hour):
        leg, rate = route.plan, discounted(route.credits_per_hour, cfg)
        ends = {("buy", leg.buy_market, leg.good), ("sell", leg.sell_market, leg.good)}
        if rate >= floor_rate(cfg) and not ends & used:
            used |= ends
            rates.append(rate)
    return rates


async def estimate(hq: ExpandHq, markets: Markets, trade: SystemTrade, cfg: ExpandConfig) -> list[float]:
    ship = next(iter(haulers(markets.look)), None)
    if ship is None:
        return []
    speed = await hq.ship_speed(ship.symbol) or cfg.trader_speed
    routes = await hq.intra_routes(trade.system, speed, ship.cargo_capacity, ship.fuel_capacity, cfg.price_age)
    return independent(routes, cfg)


def pays(rate: float, cost: int, jumps: int, progress: ExpandProgress, markets: Markets, cfg: ExpandConfig) -> bool:
    """`rate` over the hours left before the reset after the ship got there exceeds what it costs."""
    hours = min(cfg.ship_payback_hours, hours_left(progress.reset_at, markets.look.now)) - jumps * cfg.jump_hours
    return rate * max(0.0, hours) > cost
