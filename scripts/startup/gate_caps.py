"""What a gate material may cost per unit, `(gate_cap_start + gate_cap_rise * x^3) x base price`, x the share of all
the gate's units already delivered and the base price the first one read at its seller (BuildGate's `base_prices`);
and what the trickle may spend."""
import math

from scripts.startup.choice import CONTRACT
from scripts.startup.config import StartupConfig
from scripts.startup.income import HOUR
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def multiple(cfg: StartupConfig, progress_share: float) -> float:
    return cfg.gate_cap_start + cfg.gate_cap_rise * progress_share ** 3


def base_prices(obs: Observation, progress: Progress) -> dict[str, int]:
    """Per material: the first base price any gate reported (kept in Progress, so a later gate operation or a
    restart does not move it); until one has, the resting price."""
    for gate in obs.of_kind("build_gate"):
        for good, price in gate.base_prices.items():
            progress.gate_base_prices.setdefault(good, price)
    return {**obs.resting, **progress.gate_base_prices}


def caps(obs: Observation, progress: Progress, cfg: StartupConfig) -> dict[str, int] | int | None:
    """BuildGate's `max_unit_price`: `gate_max_unit_price` if given, else the formula per material still needed that
    has a base price (another is left to BuildGate's own rule); None before the construction site or any price was
    read."""
    if cfg.gate_max_unit_price is not None:
        return cfg.gate_max_unit_price
    if obs.gate_progress is None:
        return None
    base, at = base_prices(obs, progress), multiple(cfg, obs.gate_progress)
    return {good: math.ceil(at * base[good]) for good in obs.gate_goods or [] if good in base} or None


def surplus(obs: Observation, cfg: StartupConfig) -> bool:
    """Enough credits lie idle to put more ships on the gate and spend without the allowance (`gate_surplus`)."""
    return cfg.gate_surplus > 0 and (obs.credits or 0) >= cfg.gate_surplus


def net_per_hour(obs: Observation, progress: Progress) -> float | None:
    """What the run measurably nets per hour: the command ship's contracts (while it does them) and the pool's
    trading; None when neither has been measured."""
    parts = []
    contracts = obs.income.contract_rate if obs.income.contract_rate is not None else progress.contract_rate
    if progress.command_mode == CONTRACT and contracts is not None:
        parts.append(contracts)
    if obs.income.trade_rate is not None:
        parts.append(obs.income.trade_rate * len(obs.pool_members()))
    return sum(parts) if parts else None


def spend_cap(cfg: StartupConfig, spent: int, net: float | None) -> int:
    """BuildGate's `max_spend` for one window of trickle: what it has spent plus the window's share of the net, so it
    buys only that much more before the next refresh."""
    allowance = max(0.0, net or 0.0) * cfg.gate_trickle_share * cfg.gate_trickle_window / HOUR
    return spent + int(allowance)
