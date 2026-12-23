"""Trading comes first: whether the trade pool has trades waiting, and how many ships it is short of."""
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation


def trades_waiting(obs: Observation) -> bool:
    """Every pool ship is busy and trading is measured to pay: one more ship would find work."""
    pool = obs.trade_pool()
    return pool is not None and not pool.idle and (obs.income.trade_rate or 0) > 0


def short_of_traders(obs: Observation, cfg: StartupConfig) -> int:
    """Ships missing from the `trade_ships` that must be trading (lent and feeding ones do not), while trades wait."""
    return max(0, cfg.trade_ships - len(obs.trade_pool().ships)) if trades_waiting(obs) else 0
