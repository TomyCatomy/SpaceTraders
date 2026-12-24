"""One more trader for a system that wants one, only if it earns its cost back before the reset: an idle hauler
(`idle.py`) for any such system first, else one bought for the most profitable system its pool is short."""
from scripts.common.actions import Action, wait
from scripts.common.api import AddMembers, BuyDetail, BuyEntry, StartOperation
from scripts.common.earning.ship_fund import saving_for
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.depth import pays
from scripts.expand.markets.idle import KEY, Want, send_idle, wants
from scripts.expand.markets.look import POOL, Markets, SystemTrade
from scripts.expand.markets.paths import gate_path
from scripts.expand.markets.pools import target
from scripts.expand.progress import ExpandProgress


async def acquire(hq: ExpandHq, markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """Also sets what is saved for a trader (`progress.ship_fund`): unchanged while an order is under way, until the
    ship is paid for."""
    if markets.busy:
        progress.ship_fund = 0 if markets.look.incoming else progress.ship_fund
        return []
    progress.ship_fund = 0
    since = progress.since(KEY, markets.look.now)
    recent = since is not None and since < cfg.retry_seconds  # still saved for, not ordered again
    short = [await wants(hq, markets, t, progress, cfg) for t in markets.systems.values()]
    short = sorted(filter(None, short), key=lambda w: (w.trade.pool is not None, -w.trade.quote))  # untapped first
    for get in (send_idle, _order):
        for want in short:
            market = next(iter(await hq.markets(want.trade.system)), None)
            if market is None:
                continue
            sent = dict(progress.sent)
            if found := await get(hq, markets, want, market.symbol, progress, cfg):
                if recent and not found.waiting:
                    progress.sent = sent  # held back: nothing was sent
                    return []
                if not found.waiting:
                    _grow(want.trade, progress)
                return [found]
    return []


def _grow(trade: SystemTrade, progress: ExpandProgress) -> None:
    """A pool that gets a ship beyond its size keeps it: its size is judged again after `size_interval`."""
    record = progress.markets[trade.system]
    if trade.pool is not None and len(trade.members) >= target(trade, record):
        record.size = len(trade.members) + 1


async def _order(hq: ExpandHq, markets: Markets, want: Want, market: str, progress: ExpandProgress,
                 cfg: ExpandConfig) -> Action | None:
    """One bought (HQ picks the yard by price plus the way), only for what the pool's size asks."""
    trade = want.trade
    if len(trade.members) >= target(trade, progress.markets[trade.system]) or trade.spare:
        return None
    prices = await hq.ship_type_prices(cfg.trader_type)
    path = await gate_path(hq, markets.look.system, trade.system, {markets.look.system, *progress.systems})
    if not prices or path is None:
        return None
    cost = prices[0].purchase_price + (markets.look.jump_price or cfg.antimatter_estimate) * len(path)
    if not pays(want.rate, cost, len(path), progress, markets, cfg):
        return wait(KEY, f"{trade.system}: a trader at about {cost:,} would not pay back")
    progress.ship_fund = saving_for(cost)
    room = await hq.budget_room("expand:ship", "SHIP")
    if room is None or room < cost:
        return wait(KEY, f"{trade.system}: saving for a trader at about {cost:,}")
    return _buy(trade, market, cfg, cost)


def _buy(trade: SystemTrade, market: str, cfg: ExpandConfig, cost: int) -> Action:
    order = BuyDetail(type=cfg.trader_type, delivery=True, deliver_to=market)
    if trade.pool is None:
        command = StartOperation(kind="trade", ships={"ship": [BuyEntry(buy=order)]},
                                 labels=["expand", POOL + trade.system])
    else:
        command = AddMembers(operation_id=trade.pool.id, buy=[order])
    return Action(KEY, f"buy a {cfg.trader_type} for {trade.system}, about {cost:,} with the way there "
                       f"(best route {trade.quote:,.0f}/h)", command)
