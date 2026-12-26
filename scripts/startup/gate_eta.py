"""When the gate will be finished, from what was delivered lately (the gate data log), cut short to be safe."""
from datetime import timedelta

from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def gate_hours_left(obs: Observation, progress: Progress, cfg: StartupConfig) -> float:
    """
    Hours until the gate is expected complete: per material, what is left at the units/h delivered over the last
    `eta_window`, the slowest of them, times `eta_caution` (deliveries speed up, and too short an estimate only means
    a ship less). Recomputed every time. Infinite while nothing was delivered long enough to tell (a gate not yet
    supplied or standing still is not about to be finished): then `ship_payback_hours` alone limits a purchase.
    """
    paced = [units / pace for good, units in (obs.gate_needs or {}).items()
             if units > 0 and (pace := _pace(obs, progress, cfg, good, units)) is not None]
    return max(paced) * cfg.eta_caution if paced else float("inf")


def _pace(obs: Observation, progress: Progress, cfg: StartupConfig, good: str, units: int) -> float | None:
    since = obs.now - timedelta(seconds=cfg.eta_window)
    first = next((r for r in progress.data if r.good == good and r.remaining is not None and r.at >= since), None)
    if first is None or (obs.now - first.at).total_seconds() < cfg.eta_min_span or first.remaining <= units:
        return None
    return (first.remaining - units) * 3600 / (obs.now - first.at).total_seconds()
