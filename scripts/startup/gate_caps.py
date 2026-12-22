"""The gate's trickle and price stages as pure functions: what to spend, and what a unit may cost, at these credits."""
import math

from scripts.startup.choice import CONTRACT
from scripts.startup.config import StartupConfig
from scripts.startup.income import HOUR
from scripts.startup.observe import Observation
from scripts.startup.plan import paused as _paused
from scripts.startup.plan import pick_maker
from scripts.startup.progress import Phase, Progress

STAGE = "gate_stage:"


def stages(cfg: StartupConfig) -> list[tuple[int, float]]:
    """`gate_stages` as pairs (a JSON config gives lists)."""
    return [(int(credits), float(multiple)) for credits, multiple in cfg.gate_stages]


def applied_stage(progress: Progress) -> int | None:
    """The highest stage set on the gate so far (its milestones only go up), None before the first."""
    return max((int(name[len(STAGE):]) for name in progress.milestones if name.startswith(STAGE)), default=None)


def stage_for(cfg: StartupConfig, credits: int | None, applied: int | None, phase: Phase) -> int:
    """Stage 0 is the trickle's premium, stage n the n-th of `gate_stages`. It never goes down (spending lowers the
    credits), and the GATE phase takes the highest."""
    if phase.at_least(Phase.GATE):
        return len(stages(cfg))
    reached = sum(1 for need, _ in stages(cfg) if credits is not None and credits >= need)
    return max(reached, applied or 0)


def multiple(cfg: StartupConfig, stage: int) -> float:
    return cfg.gate_trickle_premium if stage <= 0 else stages(cfg)[stage - 1][1]


def surplus(obs: Observation, cfg: StartupConfig) -> bool:
    """Enough credits lie idle to buy the gate without waiting for the makers' supply (`gate_surplus`)."""
    return bool(cfg.gate_stages) and cfg.gate_surplus > 0 and (obs.credits or 0) >= cfg.gate_surplus


def surplus_multiples(obs: Observation, cfg: StartupConfig) -> dict[str, float] | None:
    """With a surplus, the price cap's multiple per material: the one with the most units left the higher."""
    if not surplus(obs, cfg) or not obs.gate_needs:
        return None
    most = max(obs.gate_needs.values())
    return {good: cfg.gate_surplus_multiple if units >= most else cfg.gate_surplus_ahead
            for good, units in obs.gate_needs.items()}


def paused(obs: Observation, progress: Progress, cfg: StartupConfig) -> dict[str, str]:
    """Goods whose maker's supply is low (`gate_pause_supply`) while the gate is on schedule and there is no surplus:
    good -> reason."""
    if progress.plan is None or obs.gate_needs is None or surplus(obs, cfg):
        return {}
    supply = {g: (pick_maker(ms).supply if ms else None) for g, ms in obs.makers.items()}
    return _paused(progress.plan, obs.gate_needs, supply, obs.now, cfg.gate_hours, cfg.gate_pause_supply,
                    cfg.gate_behind_slack)


def caps(cfg: StartupConfig, resting: dict[str, int], goods: list[str], stage: int,
         pause: dict[str, str] | None = None, multiples: dict[str, float] | None = None) -> dict[str, int]:
    """The unit price cap per good still needed: the stage's multiple (or the good's own from `multiples`) x its
    resting price; 0 (never bought) for a good with no price seen in the resting window or whose buying is paused."""
    at = multiples or {}
    return {good: math.ceil(at.get(good, multiple(cfg, stage)) * resting[good])
            if good in resting and good not in (pause or {}) else 0 for good in goods}


def full_cap(cfg: StartupConfig, resting: dict[str, int], goods: list[str] | None,
             pause: dict[str, str] | None = None,
             multiples: dict[str, float] | None = None) -> dict[str, int] | int | None:
    """The GATE phase's `max_unit_price`: `gate_max_unit_price` if given, else the highest stage (or `multiples`) x
    each good's resting price (a good with none seen is left to BuildGate's known price x 1.25); None without
    stages."""
    if cfg.gate_max_unit_price is not None or not cfg.gate_stages or not goods:
        return cfg.gate_max_unit_price
    top = caps(cfg, resting, goods, len(stages(cfg)), pause, multiples)
    return {k: v for k, v in top.items() if v or k in (pause or {})} or None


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


def reserve(cfg: StartupConfig, obs: Observation, net: float | None) -> int:
    """BuildGate's credit reserve for one window of trickle: the credits now less the window's share of the net, never
    below `gate_reserve`, so it can spend only that much before the next refresh."""
    allowance = max(0.0, net or 0.0) * cfg.gate_trickle_share * cfg.gate_trickle_window / HOUR
    return max(cfg.gate_reserve, int((obs.credits or 0) - allowance))
