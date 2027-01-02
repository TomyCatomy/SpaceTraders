"""What a controller reads over HQ about a running actor's state (`GET /observation`): per kind, only the fields it
decides by. Like `describe.py`, by kind and `getattr`, without importing the kinds' modules."""
from collections.abc import Callable
from typing import Any

from actors.extract import SIPHON
from actors.extraction.rank import SIPHON_GOODS
from runtime.stalled import parked_note
from runtime.state import BaseState

_FIELDS = {
    "multi_ship": ("ships", "lent"),
    "scout_probe": ("ship", "balanced"),
    "sequence": ("ship",),
    "stay": ("ship", "at", "since"),
    "station": ("ship", "dest", "then"),
    "buy_ships": ("then",),
    "supply_plan": ("ship", "market", "good", "source", "reason", "sold", "max_loss_per_unit", "wind_down"),
    "contract_plan": ("expected_margin", "buyers"),
    "build_gate": ("borrowed", "batches", "waiting", "spent", "max_spend", "borrow", "max_unit_price",
                   "base_prices"),
    "extraction": ("sites", "transports", "sizing", "cycles", "yields", "ship_failures", "problems", "stopping"),
}


def _multi_ship(state: Any) -> dict[str, Any]:
    return {"template": {"kind": state.template.kind, "system": getattr(state.template, "system", None)},
            "idle": state.idle()}


def _extraction(state: Any) -> dict[str, Any]:
    """`site_yields`: what each site with extractors is known to give (a gas giant's gases, else what was seen)."""
    return {"all_ships": state.all_ships(), "legs": list(state.legs), "site_yields": {
        s.waypoint: sorted(SIPHON_GOODS) if s.mode == SIPHON else state.site_goods.get(s.waypoint, [])
        for s in state.sites if s.extractors}}


_EXTRA: dict[str, Callable[[Any], dict[str, Any]]] = {"multi_ship": _multi_ship, "extraction": _extraction}


def actor_view(state: BaseState) -> dict[str, Any]:
    view = {"kind": state.kind, "actor_id": state.actor_id, "paused": state.paused, "finished": state.finished,
            "last_error": state.last_error, "parked": state.parked(), "parked_note": parked_note(state)}
    view.update({name: getattr(state, name) for name in _FIELDS.get(state.kind, ())})
    view.update(_EXTRA.get(state.kind, lambda _: {})(state))
    return view
