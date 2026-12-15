"""The lease view: the persisted leases joined with the cache's ships."""
import json
from typing import Any

from runtime.leases import SHIP_PREFIX
from runtime.supervisor import Supervisor


def lease_snapshot(supervisor: Supervisor) -> list[dict[str, Any]]:
    """The persisted leases joined with the cache's ships (`store.lease_holders_with_ships()`), JSON-ready."""
    store = supervisor.store
    ships = {(row.ship, row.actor_id): row for row in store.lease_holders_with_ships()}
    return [_lease_entry(supervisor, ships, resource, actor_id)
            for resource, holders in store.leases().items() for actor_id in holders]


def _lease_entry(supervisor: Supervisor, ships: dict, resource: str, actor_id: str) -> dict[str, Any]:
    ship = resource.removeprefix(SHIP_PREFIX) if resource.startswith(SHIP_PREFIX) else None
    row = ships.get((ship, actor_id))
    holder = supervisor.get(actor_id)
    cached = row.cached if row is not None else None
    return {"resource": resource, "ship": ship, "actor_id": actor_id,
            "actor_kind": row.actor_kind if row is not None else (holder.kind if holder else None),
            "actor_paused": bool(holder and holder.paused),
            "ship_data": json.loads(cached.data) if cached is not None else None,
            "ship_fetched_at": cached.fetched_at.isoformat() if cached is not None else None}
