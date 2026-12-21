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
    obs.gate_goods = [m.tradeSymbol for m in cached.value.materials if m.fulfilled < m.required]
    since = obs.now - timedelta(seconds=cfg.gate_resting_window)
    for good in obs.gate_goods:
        seen = reader.price_history(good=good, system=obs.system, since=since, limit=None)
        prices = [p.purchase_price for p in seen if p.purchase_price > 0]
        if prices:
            obs.resting[good] = min(prices)
