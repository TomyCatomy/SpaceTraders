"""The reads behind the after-the-gate hook: the gate's connections and the shipyards cached in the systems beyond."""
from typing import TYPE_CHECKING

from scripts.startup.snapshot import Snapshot

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_next(obs: "Observation", snap: Snapshot) -> None:
    """Fill `obs.connections` (None: the gate's connections were never read) and `obs.beyond` (system -> shipyards)."""
    if snap.connections is None:
        return
    obs.connections = list(snap.connections)
    obs.beyond = dict(snap.beyond)
