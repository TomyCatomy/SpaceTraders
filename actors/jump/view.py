"""A system's gate and its connections as the cache knows them, with the jump costs (HQ view, planners)."""
from typing import Any, Iterable

from pydantic import BaseModel

from actors.jump.links import DEFAULT_ANTIMATTER_PRICE, DEFAULT_JUMP_COOLDOWN, JumpLink, system_of


class GateConnection(BaseModel):
    gate: str
    system: str
    under_construction: bool | None  # None: its system's waypoints were never read (run a `prospect` actor)
    jump_price: int  # credits to jump there from our gate (its ANTIMATTER price, else the default)
    return_price: int  # credits to jump back from there
    price_known: bool  # jump_price is a cached ANTIMATTER price, not DEFAULT_ANTIMATTER_PRICE
    cooldown: int  # seconds of reactor cooldown assumed per jump (DEFAULT_JUMP_COOLDOWN: not measured live)


class GateView(BaseModel):
    system: str
    gate: str | None  # None: no JUMP_GATE among the cached waypoints
    under_construction: bool | None
    connections: list[GateConnection] = []  # [] until the gate was read (FetchJumpGate, e.g. by `prospect`)


def gate_view(reader: Any, system: str, cooldown: int = DEFAULT_JUMP_COOLDOWN) -> GateView:
    gate = _gate(reader, system)
    if gate is None:
        return GateView(system=system, gate=None, under_construction=None)
    cached = reader.jump_gate(gate.symbol)
    connections = [] if cached is None else [_connection(reader, gate.symbol, other, cooldown)
                                             for other in cached.value.connections]
    return GateView(system=system, gate=gate.symbol, under_construction=_building(reader, gate),
                    connections=connections)


def cached_links(reader: Any, system: str, cooldown: int = DEFAULT_JUMP_COOLDOWN) -> list[JumpLink]:
    """Both directions of every jump from the system's gate to a connected gate, where both are known to be built."""
    view = gate_view(reader, system, cooldown)
    if view.gate is None or view.under_construction is not False:
        return []
    return [link for c in view.connections if c.under_construction is False
            for link in (JumpLink(origin=view.gate, dest=c.gate, antimatter=c.jump_price, cooldown=cooldown),
                         JumpLink(origin=c.gate, dest=view.gate, antimatter=c.return_price, cooldown=cooldown))]


def known_links(reader: Any, systems: Iterable[str], cooldown: int = DEFAULT_JUMP_COOLDOWN) -> list[JumpLink]:
    """`cached_links` of every one of `systems`, each direction once (the gates of both ends known to be built)."""
    found = {(link.origin, link.dest): link for system in systems for link in cached_links(reader, system, cooldown)}
    return list(found.values())


def antimatter_price(reader: Any, gate: str) -> int | None:
    """The cached ANTIMATTER purchase price at `gate`'s market (any age), if known."""
    prices = reader.prices("ANTIMATTER", system=system_of(gate)) if hasattr(reader, "prices") else []
    return next((p.purchase_price for p in prices if p.market == gate), None)


def _connection(reader: Any, ours: str, other: str, cooldown: int) -> GateConnection:
    there, back = antimatter_price(reader, ours), antimatter_price(reader, other)
    waypoint = next((w for w in _waypoints(reader, system_of(other)) if w.symbol == other), None)
    return GateConnection(gate=other, system=system_of(other),
                          under_construction=None if waypoint is None else _building(reader, waypoint),
                          jump_price=there or DEFAULT_ANTIMATTER_PRICE, return_price=back or DEFAULT_ANTIMATTER_PRICE,
                          price_known=there is not None, cooldown=cooldown)


def _waypoints(reader: Any, system: str) -> list:
    cached = reader.waypoints(system)
    return [] if cached is None else cached.value


def _gate(reader: Any, system: str):
    return next((w for w in _waypoints(reader, system) if w.type == "JUMP_GATE"), None)


def _building(reader: Any, gate) -> bool:
    """Under construction: a cached construction read that shows it complete wins over the (older) waypoint list."""
    site = reader.construction(gate.symbol)
    if site is not None and site.value.isComplete:
        return False
    return bool(gate.isUnderConstruction)
