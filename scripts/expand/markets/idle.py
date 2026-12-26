"""Idle haulers (not held, not leased, hold empty) for every system that has room for more, several at once: jumped in
from where the fewest gates lead, best paying place first. Only where it clearly pays the jumps (`worth_moving`),
and never a ship that was jumped less than `min_dwell` ago. Only jumps to pay, so it goes before buying."""
from dataclasses import dataclass

from scripts.common.actions import Action, wait
from scripts.common.api import StartOperation
from scripts.common.earning.ship_fund import saving_for
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.depth import worth_moving
from scripts.expand.markets.look import TO
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.paths import gate_path
from scripts.expand.markets.pools import target
from scripts.expand.progress import ExpandProgress

KEY = "ship"


def rate_of(trade: SystemTrade, index: int) -> float:
    """What the `index`th ship (from 0) of the system is taken to add per hour."""
    estimate = trade.values[index] if index < len(trade.values) else 0.0
    return max(estimate, trade.sizing.marginal(index) if trade.sizing else 0.0)


def short(trade: SystemTrade, progress: ExpandProgress) -> int:
    """Ships still wanted once those there and on their way are counted."""
    return target(trade, progress.markets[trade.system]) - len(trade.members) - trade.coming - len(trade.spare)


def _wants(markets: Markets, progress: ExpandProgress) -> list[tuple[float, SystemTrade]]:
    """(rate, system) of every ship missing anywhere, untapped systems' first ships before all, then best first."""
    found = []
    for trade in markets.systems.values():
        here = len(trade.members) + trade.coming + len(trade.spare)
        if trade.quote > 0:
            found += [(trade.pool is None and here + i == 0, rate_of(trade, here + i), trade)
                      for i in range(max(0, short(trade, progress)))]
    return [(rate, trade) for _, rate, trade in sorted(found, key=lambda w: (not w[0], -w[1]))]


@dataclass(frozen=True)
class Idle:
    ship: str
    system: str
    rate: float  # what it would add in its own system's pool (0: not needed there)


def _idle(markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> list[Idle]:
    """The spare haulers that may be moved, and what each would be worth where it is."""
    now, empty = markets.look.now, {s.symbol for s in markets.look.ships if s.cargo_units == 0}
    found = []
    for other in markets.systems.values():
        here = len(other.members) + other.coming
        need = target(other, progress.markets[other.system]) - here
        for i, ship in enumerate(other.spare):
            moved = progress.moved.get(ship)
            if ship in empty and (moved is None or (now - moved).total_seconds() >= cfg.min_dwell):
                found.append(Idle(ship, other.system, rate_of(other, here + i) if i < need else 0.0))
    return found


async def _best(hq: ExpandHq, markets: Markets, ships: list[Idle], dest: str, rate: float,
                progress: ExpandProgress, cfg: ExpandConfig,
                gates: dict[str, list[str]]) -> tuple[list[str], str, int] | None:
    """(path, ship, fare) of the nearest, least needed one that clearly gains by moving."""
    known, found = {markets.look.system, *progress.systems}, []
    for idle in [s for s in ships if s.system != dest]:
        if path := await gate_path(hq, idle.system, dest, known, gates):
            fare = (markets.look.jump_price or cfg.antimatter_estimate) * len(path)
            if worth_moving(rate - idle.rate, fare, len(path), progress, markets, cfg):
                found.append((len(path), idle.rate, idle.ship, path, fare))
    if not found:
        return None
    _, _, ship, path, fare = min(found)
    return path, ship, fare


async def jump_cost(hq: ExpandHq, markets: Markets, trade: SystemTrade, progress: ExpandProgress,
                    cfg: ExpandConfig) -> int | None:
    """The least it costs to jump a hauler nobody needs to `trade`'s system (None: there is none that can)."""
    known = {markets.look.system, *progress.systems}
    paths = [await gate_path(hq, i.system, trade.system, known)
             for i in _idle(markets, progress, cfg) if not i.rate and i.system != trade.system]
    price = markets.look.jump_price or cfg.antimatter_estimate
    return min((price * len(path) for path in paths if path), default=None)


async def send_idle(hq: ExpandHq, markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """This tick's jumps; the piggy bank saves for them and for the first one it cannot pay yet."""
    free, sends, fares, gates = _idle(markets, progress, cfg), [], 0, {}
    room = await hq.budget_room("jump:hauler:expand", "JUMP") or 0 if free else 0
    for rate, trade in _wants(markets, progress):
        found = await _best(hq, markets, free, trade.system, rate, progress, cfg, gates)
        market = next(iter(await hq.markets(trade.system)), None) if found else None
        if market is None:
            continue
        path, ship, fare = found
        fares += fare
        progress.ship_fund = saving_for(fares)
        if fares > room:
            return sends or [wait(KEY, f"{trade.system}: saving for the jumps of {ship}")]
        free = [f for f in free if f.ship != ship]
        _leaves(markets, progress, ship, trade.system)
        sends.append(_send(ship, trade, market.symbol, path, rate))
    return sends


def _leaves(markets: Markets, progress: ExpandProgress, ship: str, dest: str) -> None:
    """Sent: no pool or extraction takes it this tick, and it is not moved again for a while."""
    for trade in markets.systems.values():
        trade.spare = [s for s in trade.spare if s != ship]
    progress.sent[ship], progress.moved[ship] = (dest, markets.look.now), markets.look.now


def _send(ship: str, trade: SystemTrade, market: str, path: list[str], rate: float) -> Action:
    params = {"waypoint": market, "jump": True, "via": path if len(path) > 1 else []}
    command = StartOperation(kind="station", ships={"ship": [ship]}, params=params,
                             labels=["expand", TO + trade.system])
    text = f"{ship} jumps to {trade.system} to trade there ({len(path)} jump(s), about {rate:,.0f}/h expected)"
    return Action(f"{KEY}:{ship}", text, command)
