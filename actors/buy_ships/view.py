"""A ship order as front ends see it (HQ `GET /ships/orders`)."""
from typing import Any

from actors.buy_ships.state import BuyShipsState


def order_view(s: BuyShipsState) -> dict[str, Any]:
    """Status, what was ordered and where (`yards`: the shipyard per type; `sources`: the best yards as ranked, with
    their cost breakdown), and each ship bought with what it is for and where it went."""
    leaf = s.active_path()[-1]
    return {"actor_id": s.actor_id, "status": s.status.value, "phase": str(s.phase), "paused": s.paused,
            "order": dict(s.order), "fleet_target": s.fleet_target, "system": s.system, "shipyard": s.shipyard,
            "ship": s.ship, "credit_reserve": s.credit_reserve, "max_unit_price": s.max_unit_price,
            "max_total_price": s.max_total_price, "spent": s.spent, "skipped": dict(s.skipped),
            "then": _then(s.then), "handing": s.handing(), "anywhere": s.anywhere, "delivery": s.delivery,
            "deliver_to": s.deliver_to, "time_value": s.time_value, "yards": dict(s.yards),
            "sources": {t: [c.model_dump(mode="json") for c in ranked] for t, ranked in s.sources.items()},
            "targets": [t.model_dump(mode="json") if t else None for t in s.targets or []],
            "bought": [b.model_dump(mode="json", exclude={"info"}) for b in s.bought],
            "last_error": s.last_error or leaf.last_error}


def _then(then) -> Any:
    if then is None:
        return None
    if isinstance(then, list):
        return [entry.model_dump(mode="json") for entry in then]
    return then.model_dump(mode="json")
