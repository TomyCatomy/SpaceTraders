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


def earning_rate(ship_type: str, obs: Observation, cfg: StartupConfig, measured: bool = False) -> float | None:
    """
    Net credits/h a new ship of the type is taken to make; None: it is not bought to earn (probes, surveyors).
    `measured`: for a ship bought on top of the configured fleet (one more trader, a feeder), a cargo ship makes what
    the pool's completed trades say one more ship adds (sizing.py; 0: nothing, it never pays), per 40 units of hold.
    Without that: the measured rate times `rate_caution` (one more earns less than the average). Else, and while
    nothing positive is measured: `ship_rate_default` (the configured fleet is needed as a whole).
    """
    seen = (obs.income.trade_rate or 0) if measured else 0
    trader = seen * cfg.rate_caution if seen > 0 else cfg.ship_rate_default
    if measured and obs.sizing is not None:
        trader = obs.sizing.marginal(len(obs.pool_members()))
    return {SHUTTLE: trader, HAULER: 2 * trader, MINER: cfg.drone_rate, SIPHON: cfg.drone_rate}.get(ship_type)


def pays_back(price: int, ship_type: str, obs: Observation, progress: Progress, cfg: StartupConfig,
              measured: bool = False) -> bool:
    rate = earning_rate(ship_type, obs, cfg, measured)
    return rate is None or price <= rate * horizon(obs, progress, cfg)
