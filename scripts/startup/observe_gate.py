"""The reads behind the gate's trickle: the materials still missing and their resting prices."""
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from scripts.startup.config import StartupConfig

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_gate(obs: "Observation", reader: Any, cfg: StartupConfig) -> None:
    """Fill `obs.gate_goods` (from the cached construction site) and `obs.resting`: per good the lowest price any
    priced read showed in the last `gate_resting_window` seconds (where the market rests, before our buying)."""
    cached = reader.construction(obs.gate) if obs.gate else None
    if cached is None:
        return
    open_ = [m for m in cached.value.materials if m.fulfilled < m.required]
    obs.gate_needs = {m.tradeSymbol: m.required - m.fulfilled for m in open_}
    obs.gate_goods = list(obs.gate_needs)
    since = obs.now - timedelta(seconds=cfg.gate_resting_window)
    for good in obs.gate_goods:
        seen = reader.price_history(good=good, system=obs.system, since=since, limit=None)
        prices = [p.purchase_price for p in seen if p.purchase_price > 0]
        if prices:
            obs.resting[good] = min(prices)


def observe_site(obs: "Observation", reader: Any) -> None:
    """The home system's JUMP_GATE and whether it is complete (from the construction site, else the waypoint)."""
    gate = next((w for w in obs.waypoints or [] if w.type == "JUMP_GATE"), None)
    if gate is None:
        return
    obs.gate = gate.symbol
    construction = reader.construction(gate.symbol)
    if construction is not None:
        obs.gate_complete = construction.value.isComplete
    elif gate.isUnderConstruction is False:
        obs.gate_complete = True


def observe_yards(obs: "Observation", reader) -> None:
    """What each cached shipyard sells, and each type's cheapest known price."""
    for yard in obs.shipyard_waypoints():
        view = reader.shipyard(yard)
        if view is not None:
            obs.yards[yard] = [t.type for t in view.shipyard.shipTypes]
    for ship_type in {t for types in obs.yards.values() for t in types}:
        known = reader.ship_prices(ship_type, system=obs.system)
        if known:
            obs.prices[ship_type] = known[0].purchase_price
