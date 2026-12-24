"""Trading comes first: whether the trade pool is short of ships, and which cargo ships it has no use for."""
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS
from scripts.startup.observe import Observation
from scripts.startup.phases.common import extracting
from scripts.startup.progress import Progress


def trades_waiting(obs: Observation) -> bool:
    """One more ship would find paying work: the pool is under its measured size, or, while that is not judged yet,
    every pool ship is busy and trading is measured to pay."""
    pool = obs.trade_pool()
    if pool is None:
        return False
    if obs.pool_size is not None:
        return len(pool.ships) < obs.pool_size
    return not pool.idle and (obs.income.trade_rate or 0) > 0


def short_of_traders(obs: Observation, cfg: StartupConfig) -> int:
    """Ships missing from those that must be trading (lent and feeding ones do not trade)."""
    if not trades_waiting(obs):
        return 0
    size = cfg.trade_ships if obs.pool_size is None else obs.pool_size
    return max(0, size - len(obs.trade_pool().ships))


def spares(obs: Observation) -> list[str]:
    """Empty cargo ships nobody holds that the pool has no use for: once its size is judged, for other work."""
    pool = obs.trade_pool()
    if pool is None or obs.pool_size is None or trades_waiting(obs):
        return []
    taken = extracting(obs) | set(pool.ships) | set(pool.lent)
    return [s for s in obs.free(HAULERS) if s not in taken and obs.ships[s].cargo_units == 0]


def wanted_back(obs: Observation, progress: Progress, ships: list[str]) -> list[str]:
    """Of the feeders done with feeding, those the pool takes back (all, until its size is judged). The others stop
    being feeders here and are spare ships."""
    if obs.pool_size is None:
        return ships
    room = max(0, obs.pool_size - len(obs.trade_pool().ships))
    done = set(ships[room:])
    for name in ("feeders", "borrowed_feeders", "lasting_loans"):
        setattr(progress, name, [s for s in getattr(progress, name) if s not in done])
    return ships[:room]
