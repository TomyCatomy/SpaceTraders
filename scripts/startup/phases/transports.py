"""The extraction's transports follow what they are worth (haul.py), one ship per `size_interval`."""
from scripts.startup.actions import Action
from scripts.startup.api import AddMembers, RemoveMembers, RunningActor
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.traders import spares, trades_waiting
from scripts.startup.progress import Phase, Progress

KEY = "transports"


def transports(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    A spare ship (one the trade pool has no use for) joins the running extraction while one more transport adds more
    than that ship would make trading (`size_band` over it), one per `size_window`: the last one must first show in
    the sales measured. While trading is short of ships
    and would make more with one than the extraction loses without it, a transport leaves it (its cycle ends first).
    """
    haul = obs.haul
    op = next((o for o in obs.of_kind("extraction") if not o.stopping), None)
    since = progress.since(KEY, obs.now)
    if haul is None or op is None or not phase.at_least(Phase.EXTRACTION) or phase is Phase.DONE or (
            since is not None and since < cfg.size_interval):
        return []
    settled = since is None or since >= cfg.size_window
    if settled and haul.add() > _trading(obs) * (1 + cfg.size_band) and (idle := spares(obs)):
        order = AddMembers(operation_id=op.actor_id, role="transport", ships=idle[:1])
        return [Action(KEY, f"{idle[0]} joins the extraction as a transport: one more adds about {haul.add():,.0f} "
                            f"credits/h ({haul.dumped:.0f} units/h are dumped at the site, {haul.margin:.0f} a unit "
                            "better elsewhere)", order)]
    return _leave(obs, cfg, op)


def _trading(obs: Observation) -> float:
    """What one more ship would make in the trade pool."""
    return 0.0 if obs.sizing is None else obs.sizing.marginal(len(obs.trade_pool().ships))


def _leave(obs: Observation, cfg: StartupConfig, op: RunningActor) -> list[Action]:
    if obs.sizing is None or not trades_waiting(obs) or len(op.transports) < 2:
        return []
    worth = _trading(obs)
    if obs.haul.drop() >= worth * (1 - cfg.size_band):
        return []
    ship = max((s for s in op.transports if s in obs.ships), key=lambda s: obs.ships[s].cargo_capacity)
    order = RemoveMembers(operation_id=op.actor_id, ships=[ship], release=True)
    return [Action(KEY, f"{ship} leaves the extraction to trade: it would make about {worth:,.0f} credits/h there, "
                        f"the extraction loses {obs.haul.drop():,.0f}", order)]
