"""After the first freighter: above `request_limit` of the request limit over the last hour, `shed_count` shuttles are
sold, then none for `shed_dormant`. Trading shuttles go first; one doing contracts only when no other is left, and the
contract task (its rules and operations) with it, or once no shuttle is left at all. Sold ships are never the command
ship or a freighter; held ones are left alone."""
from scripts.common.actions import Action, wait
from scripts.common.api import ShipInfo
from scripts.common.earning import trade_budget
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.contracts import contract_ships, contract_task
from scripts.expand.growth.sell import sell
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress
from scripts.expand.scrap import extractor


def shuttle(ship: ShipInfo, cfg: ExpandConfig) -> bool:
    return (ship.role != "COMMAND" and 0 < ship.cargo_capacity < cfg.haul_settings().min_cargo
            and ship.fuel_capacity > 0 and not extractor(ship))


async def shed_shuttles(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """This tick's actions. The ships being sold are marked leased in `look`, so trading leaves them alone."""
    g = progress.growth
    if g.freighter_at is None:
        return []
    there = {s.symbol for s in look.ships}
    g.selling = [s for s in g.selling if s in there]
    actions = []
    if await _due(hq, look, progress, cfg):
        actions = await _choose(hq, look, progress, cfg)
    actions += await sell(hq, look, progress, cfg)
    if g.cut_at is not None:
        actions += await _ended(hq, look, cfg)
    look.leased.update(g.selling)
    return actions


async def _due(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> bool:
    at = progress.growth.shed_at
    if at is not None and (look.now - at).total_seconds() < cfg.shed_dormant:
        return False
    return await hq.request_share(cfg.request_window) > cfg.request_limit


async def _choose(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    g = progress.growth
    left = [s for s in look.ships if shuttle(s, cfg) and s.symbol not in look.held and s.symbol not in g.selling]
    contracting = await contract_ships(hq)
    order = sorted(left, key=lambda s: (s.symbol in contracting, s.symbol in look.leased, s.symbol))
    chosen = [s.symbol for s in order[:cfg.shed_count]]
    last = contracting.intersection(chosen) or (not left and not g.selling and await contract_task(hq))
    if last and g.cut_at is None:
        g.cut_at = look.now
    elif not chosen:
        return []
    g.shed_at, g.selling = look.now, g.selling + chosen
    what = f"sell {', '.join(chosen)}" if chosen else "no shuttle is left"
    what += ": end the contracts too" if last else ""
    return [Action("shed", f"over {cfg.request_limit:.0%} of the request limit: {what}", milestone="shuttles:shed")]


async def _ended(hq: ExpandHq, look: Look, cfg: ExpandConfig) -> list[Action]:
    """The contract task's end; with no shuttle left either, nothing trades on the trading budget."""
    actions = await contract_task(hq)
    if not any(shuttle(s, cfg) for s in look.ships):
        await hq.remove_budget(trade_budget.NAME)
        actions += [wait("command", f"{s.symbol} (the command ship) has no more contracts; it stays where it is")
                    for s in look.ships if s.role == "COMMAND"]
    return actions
