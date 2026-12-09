"""The ships the estimates assume, taken from our cached fleet where it has one (pure over a CacheReader)."""
from collections import Counter
from typing import Any

from actors.extract import MINE, SIPHON, extractor_mounts
from actors.prospect.score import ShipSpec

MIN_TRADE_HOLD = 20  # a ship of ours with a smaller hold (a probe, a drone) is not taken as the trade ship


def _ships(reader: Any) -> list[Any]:
    return [c.value for c in reader.ships()]


def _extracts(ship: Any) -> bool:
    return any(extractor_mounts(ship.mounts, mode) for mode in (MINE, SIPHON))


def fleet_spec(reader: Any) -> tuple[ShipSpec, str | None]:
    """The most common (hold, speed, tank) among our cached ships with a hold of MIN_TRADE_HOLD or more, a tank and
    no extractor mounts (ties: the larger hold), and the first such ship; ShipSpec's defaults and None without one."""
    traders = sorted((s for s in _ships(reader) if s.cargo.capacity >= MIN_TRADE_HOLD and s.fuel.capacity > 0
                      and not _extracts(s)), key=lambda s: s.symbol)
    if not traders:
        return ShipSpec(), None
    counts = Counter((s.cargo.capacity, s.engine.speed, s.fuel.capacity) for s in traders)
    (cargo, speed, fuel), _ = max(counts.items(), key=lambda item: (item[1], item[0][0]))
    first = next(s.symbol for s in traders if (s.cargo.capacity, s.engine.speed, s.fuel.capacity) == (cargo, speed,
                                                                                                         fuel))
    return ShipSpec(speed=speed, cargo=cargo, fuel_capacity=fuel), first


def fleet_extractor(reader: Any, mode: str) -> Any | None:
    """A cached ship of ours that extracts in `mode` (the most extracting mounts, then by symbol), if any."""
    found = [s for s in _ships(reader) if extractor_mounts(s.mounts, mode)]
    return min(found, key=lambda s: (-len(extractor_mounts(s.mounts, mode)), s.symbol), default=None)
