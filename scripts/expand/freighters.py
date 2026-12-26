"""Bulk freighters, bought one after another up to `freighters` as the piggy bank fills, each delivered to the system
that pays it best by its routes there (both markets' tradeVolume and our price moves counted: `markets/depth.py`), and
only if it pays its price back before the reset. Hauling (`haul.py`) then trades it."""
from scripts.common.actions import Action, wait
from scripts.common.api import BuyShips, ShipInfo
from scripts.common.earning.reset import hours_left
from scripts.common.earning.ship_fund import saving_for
from scripts.common.haul import haulable
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.markets.depth import ship_values
from scripts.expand.markets.paths import gate_path
from scripts.expand.progress import ExpandProgress, FreighterPlan

KEY = "freighter"
CANDIDATES = 20  # systems ranked, the best quoted first (each is one read of HQ)


def owned(look: Look, cfg: ExpandConfig) -> list[ShipInfo]:
    haul = cfg.haul_settings()
    return [s for s in look.ships if haulable(s.symbol, s.role, s.cargo_capacity, haul)]


async def freighters(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """Also sets what is saved (`progress.freighter_fund`): unchanged while an order is under way or just sent (the
    ship is not listed yet)."""
    if len(owned(look, cfg)) >= cfg.freighters:
        progress.freighter_fund = 0
        return []
    since = progress.since(KEY, look.now)
    if "buy_ships" in look.running_kinds or (since is not None and since < cfg.retry_seconds):
        return []
    progress.freighter_fund = 0
    prices = await hq.ship_type_prices(cfg.freighter_type)
    price = prices[0].purchase_price if prices else None
    if price is None or price > cfg.freighter_max_price:
        return [wait(KEY, "no shipyard known to sell a freighter at an acceptable price yet")]
    plan = await _plan(hq, look, progress, cfg)
    if plan is None:
        return [wait(KEY, "no system known where a freighter would earn anything")]
    cost = price + (look.jump_price or cfg.antimatter_estimate) * plan.jumps
    if not _repays(plan, cost, look, progress, cfg):
        return [wait(KEY, f"a freighter at about {cost:,} would not pay back before the reset")]
    progress.freighter_fund = saving_for(cost)
    room = await hq.budget_room(f"ship:{cfg.freighter_type}:expand", "SHIP")
    if room is None or room < cost:
        return [wait(KEY, f"saving for a freighter at about {cost:,}")]
    return [_buy(plan, cost, len(owned(look, cfg)), cfg)]


def _repays(plan: FreighterPlan, cost: int, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> bool:
    hours = hours_left(progress.reset_at, look.now) - plan.jumps * cfg.jump_hours
    return plan.rate * max(0.0, hours) >= cost


async def _plan(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> FreighterPlan | None:
    """The system to buy for, ranked again once `retry_seconds` old."""
    plan = progress.freighter
    if plan is None or (look.now - plan.at).total_seconds() >= cfg.retry_seconds:
        progress.freighter = await _rank(hq, look, progress, cfg)
    return progress.freighter


async def _rank(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> FreighterPlan | None:
    """The system where one more freighter earns most, counting those already there."""
    quoted = sorted((s for s, m in progress.markets.items() if m.quote > 0),
                    key=lambda s: -progress.markets[s].quote)
    there = [s.system for s in owned(look, cfg)]
    known, best = {look.system, *progress.systems}, None
    for system in dict.fromkeys([look.system, *quoted[:CANDIDATES]]):
        routes = await hq.intra_routes(system, cfg.freighter_speed, cfg.freighter_cargo, cfg.freighter_fuel,
                                       cfg.price_age)
        values = ship_values(routes, 1.0, cfg)
        rate = values[there.count(system)] if there.count(system) < len(values) else 0.0
        if rate <= 0 or (best is not None and rate <= best.rate):
            continue
        path = await gate_path(hq, look.system, system, known)
        if path is not None:
            market = max(routes, key=lambda r: r.credits_per_hour).plan.buy_market
            best = FreighterPlan(system=system, market=market, rate=rate, jumps=len(path), at=look.now)
    return best


def _buy(plan: FreighterPlan, cost: int, have: int, cfg: ExpandConfig) -> Action:
    order = BuyShips(ship_type=cfg.freighter_type, delivery=True, deliver_to=plan.market,
                     max_price=cfg.freighter_max_price)
    return Action(KEY, f"buy freighter {have + 1} of {cfg.freighters} for {plan.system}, about {cost:,} with the way "
                       f"there (at least {plan.rate:,.0f}/h there)", order)
