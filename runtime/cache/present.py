"""A cached ship as it is now: what only time changes is applied on read; the stored row stays as the API said."""
from datetime import datetime

from models.fleet.ship import Ship


def as_of(ship: Ship, now: datetime) -> Ship:
    """`ship` at `now`: a flight that has ended reads IN_ORBIT, a cooldown that has expired as 0 seconds left."""
    changed = {}
    if ship.nav.status == "IN_TRANSIT" and ship.nav.route.arrival <= now:
        # The real API already names the destination as the waypoint while flying; the FakeServer does not.
        arrived = {"status": "IN_ORBIT", "waypointSymbol": ship.nav.route.destination.symbol}
        changed["nav"] = ship.nav.model_copy(update=arrived)
    cooldown = ship.cooldown
    if cooldown.remainingSeconds > 0 and cooldown.expiration is not None and cooldown.expiration <= now:
        changed["cooldown"] = cooldown.model_copy(update={"remainingSeconds": 0})
    return ship.model_copy(update=changed) if changed else ship
