"""The prospects of the home system and its gate's neighbours, from what the cache knows (after ProspectSystems)."""
from datetime import datetime

from actors.prospect.score import ShipSpec, SystemProspect, prospect, typical_prices
from actors.trade import cached_coords
from runtime.cache import CacheReader, system_of

_LISTS = (("exports", "EXPORT"), ("imports", "IMPORT"), ("exchange", "EXCHANGE"))


def system_prospects(reader: CacheReader, home: str, now: datetime,
                     ship: ShipSpec = ShipSpec()) -> list[SystemProspect]:
    """The home system first, then its neighbours, best guessed route first. Neighbours are those of the home gate's
    cached connections ([] of them before the gate was read)."""
    connections = _connections(reader, home)
    systems = [home, *sorted({system_of(gate) for gate in connections})]
    typical = typical_prices([p for system in systems for p in reader.system_prices(system)])
    found = [_one(reader, system, connections, typical, now, ship) for system in systems]
    return found[:1] + sorted(found[1:], key=lambda p: -p.best_profit_per_hour)


def _one(reader: CacheReader, system: str, connections: list[str], typical, now: datetime,
         ship: ShipSpec) -> SystemProspect:
    found = prospect(system, _listings(reader, system), cached_coords(reader, system), typical, now, ship)
    gate = _gate(reader, system, connections)
    if gate is not None:
        found.gate, found.gate_under_construction = gate.symbol, gate.isUnderConstruction
    return found


def _connections(reader: CacheReader, home: str) -> list[str]:
    gate = _gate(reader, home, None)
    cached = None if gate is None else reader.jump_gate(gate.symbol)
    return [] if cached is None else cached.value.connections


def _gate(reader: CacheReader, system: str, connections: list[str] | None):
    """The system's gate: the one among `connections`, or (None) its JUMP_GATE waypoint."""
    cached = reader.waypoints(system)
    found = [] if cached is None else cached.value
    return next((w for w in found if w.type == "JUMP_GATE" and (connections is None or w.symbol in connections)),
                None)


def _listings(reader: CacheReader, system: str) -> dict[str, list[tuple[str, str]]]:
    views = [reader.market(symbol) for symbol in reader.markets(system)]
    return {v.market.symbol: [(item.symbol, listing) for field, listing in _LISTS for item in getattr(v.market, field)]
            for v in views if v is not None}
