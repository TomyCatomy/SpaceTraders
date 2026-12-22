"""The gate's feeders: the cargo ships bought to command the feeding operations, kept out of the other roles."""
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress

FEED_LABEL = "startup:feed:"


def note_feeders(obs: Observation, progress: Progress) -> None:
    """Remember the ship of every running feed operation (a bought one is only known once it runs)."""
    feeding = {i for i, op in obs.operations.items() if any(x.startswith(FEED_LABEL) for x in op.get("labels") or [])}
    ships = {s.ship for s in obs.of_kind("supply_plan") if s.actor_id in feeding}
    progress.feeders = sorted(set(progress.feeders) | ships)
    obs.feeders = set(progress.feeders)
