"""Building the fake's HTTP responses."""
from collections.abc import Sequence
from datetime import datetime

import httpx

from harness.fake_server.rules import MOUNT_STRENGTH


def _timestamp(when: datetime) -> str:
    """Like the API: milliseconds and a Z, e.g. 2026-01-01T00:01:10.000Z."""
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parts_json(frame: str, reactor: str, engine: str, speed: int, fuel_capacity: int, mounts: Sequence[str],
                modules: Sequence[str]) -> dict:
    """Frame, reactor, engine, mounts and modules, as a ship and a shipyard's `ships` entry both show them."""
    part = {"name": "p", "description": "d", "condition": 1.0, "integrity": 1.0, "requirements": {}}
    item = {"name": "p", "description": "d", "requirements": {}}
    return {
        "frame": {**part, "symbol": frame, "moduleSlots": 1, "mountingPoints": 1, "fuelCapacity": fuel_capacity},
        "reactor": {**part, "symbol": reactor, "powerOutput": 1},
        "engine": {**part, "symbol": engine, "speed": speed},
        "modules": [{**item, "symbol": m} for m in modules],
        "mounts": [{**item, "symbol": m, **({"strength": MOUNT_STRENGTH[m]} if m in MOUNT_STRENGTH else {})}
                   for m in mounts],
    }


def _ok(data: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={"data": data})


def _page(params, items: list) -> httpx.Response:
    """Paginated like the real API: `page` from 1, `limit` 1-20 (default 10)."""
    page, limit = int(params.get("page", 1)), int(params.get("limit", 10))
    if not 1 <= limit <= 20 or page < 1:
        return _error(400, 4000, "invalid page or limit")
    return httpx.Response(200, json={"data": items[(page - 1) * limit:page * limit],
                                     "meta": {"total": len(items), "page": page, "limit": limit}})


def _error(status: int, code: int, message: str, data: dict | None = None) -> httpx.Response:
    error = {"code": code, "message": message, **({"data": data} if data is not None else {})}
    return httpx.Response(status, json={"error": error})


def _refusal(*checks: tuple) -> httpx.Response | None:
    """The error of the first check that failed, each `(failed, status, code, message[, data])`; None if none did.
    Chain stages with `or` where a later check needs an earlier one to pass."""
    return next((_error(*error) for failed, *error in checks if failed), None)


def _transaction(ship, symbol: str, kind: str, units: int, per_unit: int, total: int, at: datetime) -> dict:
    return {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": symbol, "type": kind,
            "units": units, "pricePerUnit": per_unit, "totalPrice": total, "timestamp": at.isoformat()}


def _unload(cargo: dict[str, int], symbol: str, units: int) -> None:
    """Take `units` of `symbol` out of a hold, dropping the entry when none are left."""
    cargo[symbol] -= units
    if not cargo[symbol]:
        del cargo[symbol]
