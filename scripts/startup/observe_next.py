"""The reads behind the after-the-gate hook: the gate's connections and the shipyards cached in the systems beyond."""
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_next(obs: "Observation", reader: Any) -> None:
    """Fill `obs.connections` (None: the gate's connections were never read) and `obs.beyond` (system -> shipyards)."""
    cached = reader.jump_gate(obs.gate) if obs.gate else None
    if cached is None:
        return
    obs.connections = list(cached.value.connections)
    for gate in obs.connections:
        system = gate.rsplit("-", 1)[0]
        obs.beyond[system] = sorted(w.symbol for w in reader.waypoints_with_trait(system, "SHIPYARD"))
