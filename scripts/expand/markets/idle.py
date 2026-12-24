"""An idle hauler (not held, not leased, hold empty) for a system that supports one more ship: one already there, else
jumped in from where the fewest gates lead. Only jumps to pay, so it goes before buying."""
from dataclasses import dataclass

from scripts.common.actions import Action, wait
from scripts.common.api import AddMembers, StartOperation
from scripts.common.earning.ship_fund import saving_for
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.depth import discounted, estimate, pays
from scripts.expand.markets.look import TO, Markets, SystemTrade
from scripts.expand.markets.paths import gate_path
from scripts.expand.markets.pools import target
from scripts.expand.progress import ExpandProgress

KEY = "ship"


@dataclass
class Want:
    trade: SystemTrade
    rate: float  # what one more ship is taken to make per hour


async def wants(hq: ExpandHq, markets: Markets, trade: SystemTrade, progress: ExpandProgress,
                cfg: ExpandConfig) -> Want | None:
    """One more ship: by the pool's size, or, away from home and not yet measured, by its independent routes."""
    ships, record = len(trade.members), progress.markets[trade.system]
    wanted = target(trade, record)
    if trade.quote <= 0 or (trade.spare and ships < wanted):  # the pool takes its own spare one
        return None
    if ships < wanted:
        rate = trade.sizing.marginal(ships) if trade.sizing else discounted(trade.quote, cfg)
        return Want(trade, rate)
    if trade.pool is None or trade.system == markets.look.system or record.measured:
        return None
    rates = await estimate(hq, markets, trade, cfg)
    return Want(trade, rates[ships]) if ships < len(rates) else None


async def send_idle(hq: ExpandHq, markets: Markets, want: Want, market: str, progress: ExpandProgress,
                    cfg: ExpandConfig) -> Action | None:
    trade = want.trade
    for path, ship in await _sources(hq, markets, trade, progress):
        fare = (markets.look.jump_price or cfg.antimatter_estimate) * len(path)
        if path and not pays(want.rate, fare, len(path), progress, markets, cfg):
            continue
        if not path:
            return Action(KEY, f"{ship} joins the trade pool of {trade.system}",
                          AddMembers(operation_id=trade.pool.id, ships=[ship]))
        progress.ship_fund = saving_for(fare)  # the expansion budget holds the jumps' price
        if (await hq.budget_room("expand:jump", "JUMP") or 0) < fare:
            return wait(KEY, f"{trade.system}: saving for the jumps of {ship}")
        progress.sent[ship] = (trade.system, markets.look.now)
        return _send(ship, trade, market, path)
    return None


async def _sources(hq: ExpandHq, markets: Markets, trade: SystemTrade,
                   progress: ExpandProgress) -> list[tuple[list[str], str]]:
    """(gates to jump, ship) of every system with a spare hauler it does not need itself, nearest first."""
    known = {markets.look.system, *progress.systems}
    empty = {s.symbol for s in markets.look.ships if s.cargo_units == 0}
    found = []
    for other in markets.systems.values():
        spare = [s for s in other.spare if s in empty]
        if not spare or (other is not trade and len(other.members) < target(other, progress.markets[other.system])):
            continue
        path = [] if other is trade else await gate_path(hq, other.system, trade.system, known)
        if path is not None:
            found.append((path, spare[0]))
    return sorted(found, key=lambda f: len(f[0]))


def _send(ship: str, trade: SystemTrade, market: str, path: list[str]) -> Action:
    params = {"waypoint": market, "jump": True, "via": path if len(path) > 1 else []}
    command = StartOperation(kind="station", ships={"ship": [ship]}, params=params,
                             labels=["expand", TO + trade.system])
    return Action(KEY, f"{ship} jumps to {trade.system} to trade there ({len(path)} jump(s))", command)
