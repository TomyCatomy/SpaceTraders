"""Whether a ship earns its price back in time: before the gate is finished (the price is money the gate waits for),
and once it is, before the server resets; never later than `ship_payback_hours`."""
from datetime import datetime

from scripts.startup.config import HAULER, MINER, SHUTTLE, SIPHON, StartupConfig
from scripts.startup.gate_eta import gate_hours_left
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def hours_left(progress: Progress, now: datetime) -> float:
    """Hours until the server reset (infinite while it is not known)."""
    if progress.reset_at is None:
        return float("inf")
    return max(0.0, (progress.reset_at - now).total_seconds() / 3600)


def horizon(obs: Observation, progress: Progress, cfg: StartupConfig) -> float:
    """Hours a new ship has to earn its price back."""
    until_gate = float("inf") if obs.gate is None or obs.gate_complete else gate_hours_left(obs, progress, cfg)
    return min(cfg.ship_payback_hours, hours_left(progress, obs.now), until_gate)


def earning_rate(ship_type: str, obs: Observation, cfg: StartupConfig) -> float | None:
    """
    Net credits/h a new ship of the type is taken to make; None: it is not bought to earn (probes, surveyors). A cargo
    ship beyond the pool's `trade_ships`: what its ships were measured to make lately, times `rate_caution` (one more
    trader earns less than the average), per 40 units of hold. The first `trade_ships`, and while nothing positive is
    measured: `ship_rate_default` (a young pool's ledger shows its cargo bought and not yet sold).
    """
    measured = (obs.income.trade_rate or 0) if len(obs.pool_members()) >= cfg.trade_ships else 0
    trader = measured * cfg.rate_caution if measured > 0 else cfg.ship_rate_default
    return {SHUTTLE: trader, HAULER: 2 * trader, MINER: cfg.drone_rate, SIPHON: cfg.drone_rate}.get(ship_type)


def pays_back(price: int, ship_type: str, obs: Observation, progress: Progress, cfg: StartupConfig) -> bool:
    rate = earning_rate(ship_type, obs, cfg)
    return rate is None or price <= rate * horizon(obs, progress, cfg)
