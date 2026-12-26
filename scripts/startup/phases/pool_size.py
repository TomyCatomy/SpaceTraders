"""The trade pool's size follows its completed trades (sizing.py), one ship per `size_interval`."""
from scripts.common.api import AddMembers
from scripts.common.earning.sizing import Sizing, floor_rate
from scripts.startup.actions import Action, wait
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.traders import spares, trades_waiting
from scripts.startup.progress import Phase, Progress

KEY = "pool:size"


def resize(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """From FLEET on, move `Progress.pool_size` (first: the pool as it is) one ship towards what pays, and lend a
    spare ship to a running contract that has no buyer of its own."""
    pool = obs.trade_pool()
    if pool is None or not cfg.pool_refill or not phase.at_least(Phase.FLEET) or phase is Phase.DONE:
        return []
    return _move(obs, progress, cfg, len(pool.ships)) + _help_contract(obs, progress)


def _move(obs: Observation, progress: Progress, cfg: StartupConfig, ships: int) -> list[Action]:
    seen, at = obs.sizing, progress.sized_at
    if seen is None or (at is not None and (obs.now - at).total_seconds() < cfg.size_interval):
        return []
    size = ships if progress.pool_size is None else progress.pool_size
    step = 1 if seen.grow > size else -1 if seen.keep < size else 0
    progress.pool_size, progress.sized_at = size + step, obs.now
    obs.pool_size = progress.pool_size
    return [wait(KEY, f"trade pool size {progress.pool_size} (was {size}, {ships} trade now): {_why(seen, cfg)}")]


def _why(seen: Sizing, cfg: StartupConfig) -> str:
    adds = ", ".join(f"{v / 1000:.0f}k" for v in seen.values[:8])
    return (f"{seen.rounds} rounds, busy {seen.busy_share:.0%}, {seen.per_busy_hour:,.0f} credits per busy hour, "
            f"{seen.tiny_share:.0%} of it on rounds under {floor_rate(cfg):,.0f}/h, {seen.routes} routes worth it; "
            f"ship 1, 2, ... adds {adds} per hour (grow to {seen.grow}, keep {seen.keep})")


def _help_contract(obs: Observation, progress: Progress) -> list[Action]:
    """One spare ship per contract, as a buyer; it is released when the contract ends."""
    idle = [] if trades_waiting(obs) else spares(obs)
    for plan in obs.of_kind("contract_plan"):
        key = f"spare:contract:{plan.actor_id}"
        if idle and not plan.buyers and key not in progress.attempts:
            order = AddMembers(operation_id=plan.actor_id, role="buyer", ships=[idle[-1]])
            return [Action(key, f"{idle[-1]} has no trading to do: it buys for the running contract", order)]
    return []
