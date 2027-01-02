"""The command ship, from TRADE on: contracts or trading in the pool, by the measured rates (`choice.py`)."""
from scripts.common.command import join_pool, leave_pool
from scripts.startup.actions import Action
from scripts.startup.choice import CONTRACT, TRADE, choose_mode
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.policy import COMMAND_SURVEYED, command_survey_wanted
from scripts.startup.progress import Phase, Progress


def command_ship(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    Each tick: the choice (a change is a logged Decision), then what the choice needs. Contracts: the dispatcher's
    `contract` rule is on (policy.py) and the ship, if it trades in the pool and holds nothing, leaves the pool.
    Trading: the rule is off, so the ship is not given another contract; once no contract plan holds it, it joins
    the trade pool. A running contract is never interrupted: its plan accepted and bought for it.
    While its survey tour is wanted (`command_survey_wanted`) it only leaves the pool (empty), and joins again after.
    """
    ship = obs.command_ship()
    if ship is None or progress.command_mode_at is None:
        return []
    choice = choose_mode(obs, progress, cfg)
    actions = []
    if choice.mode != progress.command_mode:
        actions.append(Action("command", f"the command ship goes to {choice.mode}: {choice.text}", mode=choice.mode))
    pool = obs.trade_pool()
    in_pool = pool is not None and ship in pool.ships
    if obs.command_surveyed and COMMAND_SURVEYED not in progress.milestones:
        actions.append(Action("command:survey", f"{ship} surveys first; then back to its work",
                              milestone=COMMAND_SURVEYED))
    if command_survey_wanted(phase, obs, progress, cfg):
        if in_pool:
            actions.append(_leave(obs, ship, pool, "to survey"))
    elif choice.mode == TRADE and not in_pool:
        actions.append(_join(obs, ship, pool))
    elif choice.mode == CONTRACT and in_pool:
        actions.append(_leave(obs, ship, pool, "for contracts"))
    return actions


def _join(obs: Observation, ship: str, pool) -> Action:
    return join_pool(ship, None if pool is None else pool.actor_id, ship in obs.leased, Action)


def _leave(obs: Observation, ship: str, pool, why: str) -> Action:
    return leave_pool(ship, obs.ships[ship].cargo_units, pool.actor_id, why, Action)
