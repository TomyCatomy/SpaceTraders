"""One hauler per (system, good, side) at a time, until the price has had time to recover.

The price model cannot be trusted with several of our ships on one good: live, 230 units from three freighters took
a sale from 5,606 to 3,250 where it expected a few percent, and two exporters of one system rose together. So a leg
claims what it will trade, whatever the market in that system: no other purchase uses it, and a sale of cargo already
aboard counts its revenue there for less."""
from datetime import datetime, timedelta

from scripts.common.haul.model import Leg, system_of

Key = tuple[str, str, str]  # system, good, "B" or "S"
Claims = dict[str, tuple[str, datetime]]  # "system good side" -> (the ship, until when)


def claim(claims: Claims, ship: str, leg: Leg, now: datetime, hold: float) -> None:
    """`leg`'s trades are `ship`'s until `hold` seconds after they are expected."""
    for f in leg.flows:
        until = now + timedelta(seconds=max(0.0, f.at - now.timestamp()) + hold)
        claims[f"{system_of(f.market)} {f.good} {f.side}"] = (ship, until)


def prune(claims: Claims, now: datetime) -> None:
    for key in [k for k, (_, until) in claims.items() if until <= now]:
        del claims[key]


def claimed(claims: Claims, but: str | None = None) -> frozenset[Key]:
    """What is claimed (by ships other than `but`)."""
    return frozenset(tuple(key.split(" ")) for key, (ship, _) in claims.items() if ship != but)
