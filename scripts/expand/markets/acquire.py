"""One more trader for the most profitable system that wants one, only if it earns its cost back before the reset."""
from scripts.common.actions import Action, wait
from scripts.common.api import AddMembers, BuyDetail, BuyEntry, StartOperation
from scripts.common.earning.reset import hours_left
from scripts.common.earning.ship_fund import saving_for
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.look import POOL, TO, Markets, SystemTrade
from scripts.expand.markets.paths import gate_path
from scripts.expand.markets.pools import target
from scripts.expand.progress import ExpandProgress

KEY = "ship"


async def acquire(hq: ExpandHq, markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """Also sets what is saved for a trader (`progress.ship_fund`): unchanged while an order is under way, until the
    ship is paid for."""
    if markets.busy:
        progress.ship_fund = 0 if markets.look.incoming else progress.ship_fund
        return []
    progress.ship_fund = 0
    since = progress.since(KEY, markets.look.now)
    recent = since is not None and since < cfg.retry_seconds  # still saved for, not ordered again
    short = [t for t in markets.systems.values()
             if t.quote > 0 and not t.spare and len(t.members) < target(t, progress.markets[t.system])]
    for trade in sorted(short, key=lambda t: (t.pool is not None, -t.quote)):  # untapped first, best route first
        market = next(iter(await hq.markets(trade.system)), None)
        if market is None:
            continue
        sent = dict(progress.sent)
        if found := await _ship_for(hq, markets, trade, market.symbol, progress, cfg):
            if recent and not found.waiting:
                progress.sent = sent  # held back: nothing was sent
                return []
            return [found]
    return []


def _pays(trade: SystemTrade, cost: int, jumps: int, progress: ExpandProgress, markets: Markets,
          cfg: ExpandConfig) -> bool:
    """The rate a new ship is taken to make (measured once the pool is, else the discounted best route), over the
    hours left before the reset after it got there, exceeds what it costs."""
    rate = trade.sizing.marginal(len(trade.members)) if trade.sizing else min(
        trade.quote * cfg.trade_quote_factor, cfg.trade_quote_cap)
    hours = min(cfg.ship_payback_hours, hours_left(progress.reset_at, markets.look.now)) - jumps * cfg.jump_hours
    return rate * max(0.0, hours) > cost


async def _ship_for(hq: ExpandHq, markets: Markets, trade: SystemTrade, market: str, progress: ExpandProgress,
                    cfg: ExpandConfig) -> Action | None:
    """A spare hauler elsewhere (only jumps to pay), else one bought (HQ picks the yard by price plus the way)."""
    known = {markets.look.system, *progress.systems}
    fare = markets.look.jump_price or cfg.antimatter_estimate
    for other in markets.systems.values():
        if other.system == trade.system or not other.spare or len(other.members) < target(
                other, progress.markets[other.system]):
            continue
        path = await gate_path(hq, other.system, trade.system, known)
        if path and _pays(trade, fare * len(path), len(path), progress, markets, cfg) \
                and markets.look.credits - markets.look.reserved >= fare * len(path):
            progress.sent[other.spare[0]] = (trade.system, markets.look.now)
            return _send(other.spare[0], trade, market, path)
    prices = await hq.ship_type_prices(cfg.trader_type)
    path = await gate_path(hq, markets.look.system, trade.system, known)
    if not prices or path is None:
        return None
    cost = prices[0].purchase_price + fare * len(path)
    if not _pays(trade, cost, len(path), progress, markets, cfg):
        return wait(KEY, f"{trade.system}: a trader at about {cost:,} would not pay back")
    progress.ship_fund = saving_for(cost)
    room = await hq.budget_room("expand:ship", "SHIP")
    if room is None or room < cost:
        return wait(KEY, f"{trade.system}: saving for a trader at about {cost:,}")
    return _buy(trade, market, cfg, cost)


def _send(ship: str, trade: SystemTrade, market: str, path: list[str]) -> Action:
    params = {"waypoint": market, "jump": True, "via": path if len(path) > 1 else []}
    command = StartOperation(kind="station", ships={"ship": [ship]}, params=params,
                             labels=["expand", TO + trade.system])
    return Action(KEY, f"{ship} jumps to {trade.system} to trade there ({len(path)} jump(s))", command)


def _buy(trade: SystemTrade, market: str, cfg: ExpandConfig, cost: int) -> Action:
    order = BuyDetail(type=cfg.trader_type, delivery=True, deliver_to=market)
    if trade.pool is None:
        command = StartOperation(kind="trade", ships={"ship": [BuyEntry(buy=order)]},
                                 labels=["expand", POOL + trade.system])
    else:
        command = AddMembers(operation_id=trade.pool.id, buy=[order])
    return Action(KEY, f"buy a {cfg.trader_type} for {trade.system}, about {cost:,} with the way there "
                       f"(best route {trade.quote:,.0f}/h)", command)
