"""What a kind needs before it can run, read from the cache now: `GET /operations/kinds` lists it, `POST /operations`
refuses with the code of an unmet need (`no_market_data`, `no_shipyard`), each with the request that would meet it."""
from dataclasses import dataclass
from typing import Any

from runtime.control import Conflict, Fix, request


@dataclass(frozen=True)
class Need:
    what: str
    ok: bool
    code: str  # the refusal when it is unmet
    fix: Fix | None = None  # a request that would meet it

    def view(self) -> dict[str, Any]:
        return {"what": self.what, "ok": self.ok, "code": self.code,
                "fix": None if self.fix is None else self.fix.model_dump(mode="json")}

    def refusal(self) -> Conflict:
        return Conflict(f"not possible yet: {self.what}", self.code, fix=[self.fix] if self.fix else [])


def _scout(label: str) -> Fix:
    return request(label, "POST", "/operations", {"kind": "scout", "ships": {"probe": ["<probe>"]}})


def needs(kind: str, reader: Any, system: str | None = None) -> list[Need]:
    """The needs of `kind` over the cache `reader` (None: nothing is known); `system`: the ship's, else any known."""
    if reader is None:
        return []
    systems = [system] if system else reader.known_systems()
    if kind == "trade":
        ok = any(reader.system_prices(s) for s in systems)
        return [Need("a priced market in the ships' system", ok, "no_market_data", _scout("scout the markets"))]
    if kind == "scout":
        ok = any(reader.waypoints(s) is not None for s in systems)
        fix = request("read the system's waypoints", "POST", "/actors", {"kind": "fetch_waypoints", "system": system})
        return [Need("the system's waypoints in the cache", ok, "no_market_data", fix if system else None)]
    if kind == "gate":
        ok = any(w.type == "JUMP_GATE" for s in systems if (c := reader.waypoints(s)) for w in c.value)
        return [Need("a jump gate among the cached waypoints", ok, "no_market_data", _scout("scout the system"))]
    return []


def shipyard_need(reader: Any, ship_type: str, system: str | None = None) -> Need:
    """Some cached shipyard sells `ship_type` (in `system` if given)."""
    ok = reader is not None and bool(reader.shipyards_selling(ship_type, system))
    return Need(f"a known shipyard selling {ship_type}", ok, "no_shipyard", _scout("scout to find shipyards"))
