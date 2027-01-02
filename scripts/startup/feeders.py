"""The gate's feeders: the cargo ships that command the feeding operations (bought, or borrowed from the trade pool),
kept out of the other roles."""
from scripts.startup.actions import Action
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress

FEED_LABEL = "startup:feed:"


def note_feeders(obs: Observation, progress: Progress) -> None:
    """Remember the ship of every running feed operation (a bought one is only known once it runs)."""
    feeding = {i for i, op in obs.operations.items() if any(x.startswith(FEED_LABEL) for x in op.get("labels") or [])}
    ships = {s.ship for s in obs.of_kind("supply_plan") if s.actor_id in feeding}
    pool = obs.trade_pool()  # a ship in the pool again is no feeder any more
    back = set(progress.feeders) & set(pool.ships if pool is not None else [])
    progress.borrowed_feeders = [s for s in progress.borrowed_feeders if s not in back]
    progress.lasting_loans = [s for s in progress.lasting_loans if s not in back]
    progress.feeders = sorted((set(progress.feeders) - back) | ships | set(progress.borrowed_feeders))
    obs.feeders, obs.pool_size = set(progress.feeders), progress.pool_size


def note_loan(progress: Progress, action: Action) -> None:
    """A borrow or a return that succeeded."""
    if action.borrow is not None:
        progress.borrowed_feeders = sorted({*progress.borrowed_feeders, action.borrow})
        progress.feeders = sorted({*progress.feeders, action.borrow})
        progress.lasting_loans = sorted({*progress.lasting_loans, action.borrow} if action.lasting else
                                        set(progress.lasting_loans) - {action.borrow})
    if action.returned is not None:
        progress.borrowed_feeders = [s for s in progress.borrowed_feeders if s != action.returned]
        progress.feeders = [s for s in progress.feeders if s != action.returned]
        progress.lasting_loans = [s for s in progress.lasting_loans if s != action.returned]
