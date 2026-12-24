"""What the startup run leaves behind: its budgets (taken over) and its feeds of the finished gate (wound down)."""
from scripts.common.actions import Action
from scripts.common.api import UpdateOperation
from scripts.common.earning import trade_budget
from scripts.expand.hq import ExpandHq
from scripts.expand.look import ENDED
from scripts.expand.markets.look import Markets
from scripts.expand.progress import ExpandProgress

SHIP_FUND = "ships"  # the startup run's savings for one ship: nothing would ever spend or remove it


async def keep_budgets(hq: ExpandHq, markets: Markets, progress: ExpandProgress) -> None:
    """Drop the ship fund once; keep the trading budget at a load of every pool's ships and the command ship."""
    look = markets.look
    if "ship_fund_removed" not in progress.milestones:
        await hq.remove_budget(SHIP_FUND)
        progress.reach("ship_fund_removed", look.now)
    pooled = {m.ship for t in markets.systems.values() if t.pool for m in t.pool.ships}
    ships = {s.symbol: s for s in look.ships}
    traders = [s for s in ships if s in pooled or (pooled and ships[s].role == "COMMAND")]
    price = await hq.unit_price(look.system, trade_budget.TRADERS) if traders else None
    if price is not None:
        room = sum(ships[s].cargo_capacity for s in traders)
        await hq.set_budget(trade_budget.NAME, trade_budget.trading_body(room, price, traders, {}))


async def wind_down_feeds(hq: ExpandHq) -> list[Action]:
    """Feeds of the gate's makers buy for nothing now: they sell what is aboard and end, freeing their ships."""
    actions = []
    for op in await hq.operations_of("supply_market"):
        if op.status in ENDED or (await hq.operation_params(op.id)).get("wind_down"):
            continue
        actions.append(Action(f"feed:{op.id}", f"the gate is complete: wind down the feed {op.id}",
                              UpdateOperation(operation_id=op.id, params={"wind_down": True})))
    return actions
