"""The value a kind's limit compares (`per`): resolved, so an unset gate means the gate it will build."""
from typing import Any

JUMP_GATE = "JUMP_GATE"


def limit_value(per: str, value: Any, system: str | None, reader: Any) -> Any:
    """`value` of the limit field `per` for an operation in `system`. A gate left unset is the system's JUMP_GATE
    (from the cache `reader`; `<system>-JUMP_GATE` when not cached, so unresolved ones of a system still match)."""
    if per != "gate" or value is not None or system is None:
        return value
    cached = reader.waypoints(system) if reader is not None else None
    found = next((w.symbol for w in cached.value if w.type == JUMP_GATE), None) if cached else None
    return found or f"{system}-{JUMP_GATE}"


def same_limit_value(per: str, a: Any, b: Any) -> bool:
    """Whether two resolved values of `per` are the same. An unresolved gate (`<system>-JUMP_GATE`, the system's
    waypoints not cached) matches any gate of its system, whatever symbol the other names."""
    if a == b:
        return True
    if per != "gate" or not isinstance(a, str) or not isinstance(b, str):
        return False
    return any(x.endswith(f"-{JUMP_GATE}") and x.removesuffix(f"-{JUMP_GATE}") == y.rsplit("-", 1)[0]
               for x, y in ((a, b), (b, a)))
