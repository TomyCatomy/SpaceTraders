"""The extraction's transports follow what they are worth (common/earning/transports.py)."""
from scripts.common.earning.transports import follow_worth
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.traders import spares, trades_waiting
from scripts.startup.progress import Phase, Progress

KEY = "transports"


def transports(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """From EXTRACTION on, one ship joins or leaves the running extraction by what it is worth there and trading."""
    op = next((o for o in obs.of_kind("extraction") if not o.stopping), None)
    if obs.haul is None or op is None or not phase.at_least(Phase.EXTRACTION) or phase is Phase.DONE:
        return []
    pool = obs.trade_pool()
    trading = None if obs.sizing is None else obs.sizing.marginal(len(pool.ships))
    change = follow_worth(obs.haul, op, obs.ships, spares(obs), trading, trades_waiting(obs), cfg,
                          progress.since(KEY, obs.now))
    return [] if change is None else [Action(KEY, *change)]
