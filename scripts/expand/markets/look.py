"""What one tick knows about trading, per system."""
from datetime import timedelta

from scripts.common.api import ShipInfo
from scripts.common.api.game import TradeRound
from scripts.common.earning import floor_rate, measure
from scripts.common.haul import haulable
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq, Operation
from scripts.expand.look import ENDED, Look
from scripts.expand.markets.depth import ship_values
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.progress import ExpandProgress

_TOOLS = ("MOUNT_MINING_LASER", "MOUNT_GAS_SIPHON", "MOUNT_SURVEYOR")
POOL, TO = "expand:trade:", "expand:to:"


def haulers(look: Look, cfg: ExpandConfig) -> list[ShipInfo]:
    """Cargo ships the pools could trade with: not the command ship, a probe, an extractor, or (while hauling is on)
    a ship it takes: the two never compete for one."""
    haul = cfg.haul_settings()
    return [s for s in look.ships if s.role != "COMMAND" and s.cargo_capacity > 0 and s.fuel_capacity > 0
            and not any(m.startswith(_TOOLS) for m in s.mounts)
            and not (haul.enabled and haulable(s.symbol, s.role, s.cargo_capacity, haul))]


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
    pools = [op for op in await hq.operations_of("trade")  # cross-system pools roam: the operator's to size
             if op.status not in ENDED and not op.params.get("cross_system")]
    for op in pools:
        systems.setdefault(pool_system(op, look), SystemTrade(pool_system(op, look))).pool = op
    if any(s.symbol in progress.sent and s.system != progress.sent[s.symbol][0] for s in look.ships):
        await hq.rescan()
    for ship in haulers(look, cfg):
        if ship.symbol not in look.leased | look.held and ship.system in systems and _there(ship, progress, look, cfg):
            systems[ship.system].spare.append(ship.symbol)
    command = next((s.symbol for s in look.ships if s.role == "COMMAND"), None)
    for trade in systems.values():
        trade.command = command
    await _rates(hq, systems, progress, look, cfg, elsewhere or {})
    await _coming(hq, systems, progress, look, cfg)
    return Markets(look, systems, _busy(look, pools))


async def _rates(hq: ExpandHq, systems: dict[str, SystemTrade], progress: ExpandProgress, look: Look,
                 cfg: ExpandConfig, elsewhere: dict[str, float]) -> None:
    ship = next(iter(haulers(look, cfg)), None)
    speed = None if ship is None else await hq.ship_speed(ship.symbol)
    speed = speed or cfg.trader_speed
    hold, tank = (ship.cargo_capacity, ship.fuel_capacity) if ship else (cfg.trader_cargo, cfg.trader_fuel)
    since = look.now - timedelta(seconds=cfg.size_window + 3600)
    for s in systems.values():
        quote = await hq.trade_rate(s.system, speed, hold, tank, cfg.price_age)
        s.quote = quote if quote * cfg.trade_quote_factor >= floor_rate(cfg) else 0.0  # else not worth a ship
        if s.pool is not None:
            rounds = [r for r in await hq.trade_rounds(s.pool.id, since) if r.ship != s.command]
            s.sizing = measure(rounds, look.now, len(s.members), cfg, elsewhere.get(s.system, 0.0))
            s.ratio = _ratio(rounds, look, cfg)
        record = progress.markets.get(s.system)
        routes = await hq.intra_routes(s.system, speed, hold, tank, cfg.price_age) if s.quote else []
        s.values = ship_values(routes, 1.0 if record is None else record.factor, cfg)


def _ratio(rounds: list[TradeRound], look: Look, cfg: ExpandConfig) -> float | None:
    """Credits made over credits planned, over the window's finished rounds (None: too few)."""
    since = look.now - timedelta(seconds=cfg.size_window)
    done = [r for r in rounds if r.finished_at and r.finished_at > since and r.actual is not None and r.expected]
    planned = sum(r.expected for r in done)
    return None if len(done) < 3 or planned <= 0 else sum(r.actual for r in done) / planned


async def _coming(hq: ExpandHq, systems: dict[str, SystemTrade], progress: ExpandProgress, look: Look,
                  cfg: ExpandConfig) -> None:
    """The ships on their way to each system: in a station operation, or just sent."""
    ships: dict[str, set[str]] = {}
    for op in await hq.operations_of("station"):
        if op.status not in ENDED and (dest := _labelled(op, TO)):
            ships.setdefault(dest, set()).update(m.ship for m in op.ships)
    where = {s.symbol: s.system for s in look.ships}
    for ship, (dest, at) in progress.sent.items():
        if where.get(ship) != dest and (look.now - at).total_seconds() < cfg.retry_seconds:
            ships.setdefault(dest, set()).add(ship)
    for s in systems.values():
        s.coming = len(ships.get(s.system, set()) - set(s.members) - set(s.spare))


def _busy(look: Look, pools: list[Operation]) -> str | None:
    """Why no ship is to be bought or fetched now."""
    if look.incoming or "buy_ships" in look.running_kinds or any(op.status == "starting" for op in pools):
        return "a bought ship is not delivered yet"
    return None
