"""More traders for the systems that want them: idle haulers first (`idle.py`, several at once), else one bought (rule
2, `shuttle.py`), only for a system's first or one its completed rounds ask for, only if it earns its cost back soon
enough (`depth.repays`) and jumping an idle one there is not cheaper. Price estimates alone buy nothing."""
from scripts.common.actions import Action, wait
from scripts.common.api import AddMembers, BuyDetail, BuyEntry, StartOperation
from scripts.common.earning.ship_fund import saving_for
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.depth import discounted, repays
from scripts.expand.markets.idle import KEY, jump_cost, rate_of, send_idle, short
from scripts.expand.markets.look import POOL
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.paths import gate_path
from scripts.expand.markets.shuttle import may_buy_shuttle
from scripts.expand.progress import ExpandProgress


async def acquire(hq: ExpandHq, markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """Also sets what is saved for a trader or jumps (`progress.ship_fund`): unchanged while an order is under way,
    until the ship is paid for. And whether rule 2 is still to be done (`growth.shuttle_wanted`)."""
    if markets.busy:
        progress.ship_fund = 0 if markets.look.incoming else progress.ship_fund
        return []
    progress.ship_fund = 0
    if sends := await send_idle(hq, markets, progress, cfg):
        progress.growth.shuttle_wanted = False  # one is idle
        return sends
    wanting = [t for t in markets.systems.values() if _buys(t, progress)]
    if not wanting or not await may_buy_shuttle(hq, markets, progress, cfg):
        progress.growth.shuttle_wanted = False
        return []
    progress.growth.shuttle_wanted = True
    if "buy_ships" in markets.look.running_kinds:  # one order runs at a time
        return []
    return await _first_order(hq, markets, wanting, progress, cfg)


async def _first_order(hq: ExpandHq, markets: Markets, wanting: list[SystemTrade], progress: ExpandProgress,
                       cfg: ExpandConfig) -> list[Action]:
    since = progress.since(KEY, markets.look.now)
    recent = since is not None and since < cfg.retry_seconds  # still saved for, not ordered again
    said = []
    for trade in sorted(wanting, key=lambda t: (t.pool is not None, -t.quote)):  # untapped first
        market = next(iter(await hq.markets(trade.system)), None)
        if market and (found := await _order(hq, markets, trade, market.symbol, progress, cfg)):
            said = [] if recent and not found.waiting else [found]
            break
    progress.growth.shuttle_wanted = progress.ship_fund > 0  # none that pays: rule 2 has nothing to do
    return said


def _buys(trade: SystemTrade, progress: ExpandProgress) -> bool:
    """One to buy: the system has none, or its rounds say another pays; and no idle one is there."""
    ships = len(trade.members) + trade.coming
    if trade.quote <= 0 or trade.spare or short(trade, progress) <= 0:
        return False
    return ships == 0 or (trade.sizing is not None and trade.sizing.grow > ships)


async def _order(hq: ExpandHq, markets: Markets, trade: SystemTrade, market: str, progress: ExpandProgress,
                 cfg: ExpandConfig) -> Action | None:
    """One bought (HQ picks the yard by price plus the way)."""
    prices = await hq.ship_type_prices(cfg.trader_type)
    path = await gate_path(hq, markets.look.system, trade.system, {markets.look.system, *progress.systems})
    if not prices or path is None:
        return None
    cost = prices[0].purchase_price + (markets.look.jump_price or cfg.antimatter_estimate) * len(path)
    fare = await jump_cost(hq, markets, trade, progress, cfg)
    if fare is not None and fare <= cost:
        return None  # an idle hauler is cheaper: `send_idle` jumps it once that pays
    rate = rate_of(trade, len(trade.members) + trade.coming) or discounted(trade.quote, cfg)
    if not repays(rate, cost, len(path), progress, markets, cfg):
        return wait(KEY, f"{trade.system}: a trader at about {cost:,} would not pay back in time")
    progress.ship_fund = saving_for(cost)
    room = await hq.budget_room(f"ship:{cfg.trader_type}:expand", "SHIP")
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
