"""The reads behind the gate's trickle: the materials still missing and their resting prices."""
from typing import TYPE_CHECKING

from scripts.startup.snapshot import Snapshot

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_gate(obs: "Observation", snap: Snapshot) -> None:
    """Fill `obs.gate_goods` (from the cached construction site), `obs.gate_progress`, and `obs.resting`: per good the
    lowest price any priced read showed in the last `gate_resting_window` seconds (where the market rests)."""
    site = snap.construction
    if site is None:
        return
    open_ = [m for m in site.materials if m.fulfilled < m.required]
    obs.gate_needs = {m.good: m.required - m.fulfilled for m in open_}
    obs.gate_goods = list(obs.gate_needs)
    required = sum(m.required for m in site.materials)
    obs.gate_progress = sum(min(m.fulfilled, m.required) for m in site.materials) / required if required else None
    obs.resting.update({good: snap.resting[good] for good in obs.gate_goods if good in snap.resting})


def observe_site(obs: "Observation", snap: Snapshot) -> None:
    """The home system's JUMP_GATE and whether it is complete (from the construction site, else the waypoint)."""
    gate = next((w for w in obs.waypoints or [] if w.type == "JUMP_GATE"), None)
    if gate is None:
        return
    obs.gate = gate.symbol
    if snap.construction is not None:
        obs.gate_complete = snap.construction.is_complete
    elif gate.isUnderConstruction is False:
        obs.gate_complete = True
