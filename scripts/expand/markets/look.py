"""What one tick knows about trading, per system."""
from dataclasses import dataclass, field
from datetime import timedelta

from scripts.common.api import ShipInfo
from scripts.common.earning import Sizing, floor_rate, measure
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq, Operation
from scripts.expand.look import ENDED, Look
from scripts.expand.progress import ExpandProgress

_TOOLS = ("MOUNT_MINING_LASER", "MOUNT_GAS_SIPHON", "MOUNT_SURVEYOR")
POOL, TO = "expand:trade:", "expand:to:"


@dataclass
class SystemTrade:
    system: str
    quote: float = 0.0  # credits/h of the best route for one trader, from cached prices
    pool: Operation | None = None
    spare: list[str] = field(default_factory=list)  # haulers here that no actor holds
    sizing: Sizing | None = None
    command: str | None = None  # its place in a pool is its own choice (command.py): not one of the sized ships

    @property
    def members(self) -> list[str]:
        return [] if self.pool is None else [m.ship for m in self.pool.ships if m.ship != self.command]


@dataclass
class Markets:
    look: Look
    systems: dict[str, SystemTrade]
    busy: str | None = None  # a ship is already on its way: get no other meanwhile


def haulers(look: Look) -> list[ShipInfo]:
    """Cargo ships that could trade: not the command ship, a probe or an extractor."""
    return [s for s in look.ships if s.role != "COMMAND" and s.cargo_capacity > 0 and s.fuel_capacity > 0
            and not any(m.startswith(_TOOLS) for m in s.mounts)]


def _there(ship: ShipInfo, progress: ExpandProgress, look: Look, cfg: ExpandConfig) -> bool:
    """Whether the ship's scanned system can be believed: a ship sent elsewhere may be scanned where it left from
    for a while after its trip ended."""
    dest, at = progress.sent.get(ship.symbol, (ship.system, look.now))
    if dest != ship.system and (look.now - at).total_seconds() < cfg.retry_seconds:
        return False
    progress.sent.pop(ship.symbol, None)
    return True


def _labelled(op: Operation, prefix: str) -> str | None:
    return next((label[len(prefix):] for label in op.labels if label.startswith(prefix)), None)


def pool_system(op: Operation, look: Look) -> str:
    """A pool of ours names its system; any other (the startup run's) is where most of its ships are."""
    if named := _labelled(op, POOL):
        return named
    where = [s.system for s in look.ships if s.symbol in {m.ship for m in op.ships}]
    return max(set(where), key=where.count) if where else look.system


async def look_markets(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig,
                       elsewhere: dict[str, float] | None = None) -> Markets:
    """`elsewhere`: system -> what a ship makes there at other work than trading (transports.py)."""
    systems = {s: SystemTrade(s) for s in sorted({look.system, *progress.systems})}
    pools = [op for op in await hq.operations_of("trade") if op.status not in ENDED]
    for op in pools:
        systems.setdefault(pool_system(op, look), SystemTrade(pool_system(op, look))).pool = op
    if any(s.symbol in progress.sent and s.system != progress.sent[s.symbol][0] for s in look.ships):
        await hq.rescan()
    for ship in haulers(look):
        if ship.symbol not in look.leased | look.held and ship.system in systems and _there(ship, progress, look, cfg):
            systems[ship.system].spare.append(ship.symbol)
    command = next((s.symbol for s in look.ships if s.role == "COMMAND"), None)
    for trade in systems.values():
        trade.command = command
    await _rates(hq, systems, look, cfg, elsewhere or {})
    return Markets(look, systems, await _busy(hq, look, pools))


async def _rates(hq: ExpandHq, systems: dict[str, SystemTrade], look: Look, cfg: ExpandConfig,
                 elsewhere: dict[str, float]) -> None:
    ship = next(iter(haulers(look)), None)
    speed = None if ship is None else await hq.ship_speed(ship.symbol)
    hold, tank = (ship.cargo_capacity, ship.fuel_capacity) if ship else (cfg.trader_cargo, cfg.trader_fuel)
    since = look.now - timedelta(seconds=cfg.size_window + 3600)
    for s in systems.values():
        quote = await hq.trade_rate(s.system, speed or cfg.trader_speed, hold, tank, cfg.price_age)
        s.quote = quote if quote * cfg.trade_quote_factor >= floor_rate(cfg) else 0.0  # else not worth a ship
        if s.pool is not None:
            rounds = [r for r in await hq.trade_rounds(s.pool.id, since) if r.ship != s.command]
            s.sizing = measure(rounds, look.now, len(s.members), cfg, elsewhere.get(s.system, 0.0))


async def _busy(hq: ExpandHq, look: Look, pools: list[Operation]) -> str | None:
    moving = [op for op in await hq.operations_of("station") if op.status not in ENDED and _labelled(op, TO)]
    if moving:
        return f"a ship is on its way ({moving[0].id})"
    if look.incoming or "buy_ships" in look.running_kinds or any(op.status == "starting" for op in pools):
        return "a bought ship is not delivered yet"
    return None
