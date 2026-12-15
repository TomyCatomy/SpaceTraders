"""The refusals of the fleet routes: a body with an error, a `code` and the requests that fix it."""
from typing import Any

from fastapi.responses import JSONResponse


def unknown(symbols: list[str]) -> JSONResponse:
    body = {"ok": False, "error_kind": "not_found", "code": "unknown_ship", "ships": symbols, "fix": [],
            "error": f"no such ship(s) in the dispatcher's last scan: {symbols}"}
    return JSONResponse(body, status_code=404)


def conflict(ships: list[dict[str, Any]], verb: str, pools: set[str]) -> JSONResponse:
    """409 for ships that cannot be held or released now: `ship_in_operation` or `ship_incoming`."""
    names = ", ".join(f"{s['symbol']} ({_why(s)})" for s in ships)
    code = "ship_incoming" if any(s["state"] == "incoming" for s in ships) else "ship_in_operation"
    body = {"ok": False, "error_kind": "conflict", "code": code, "ships": [s["symbol"] for s in ships],
            "error": f"cannot {verb}: {names}", "fix": [r for s in ships for r in _fix(s, pools)]}
    return JSONResponse(body, status_code=409)


def _why(ship: dict[str, Any]) -> str:
    if ship["state"] == "working":
        return f"works in operation {ship['operation_id']}"
    if ship["state"] == "incoming":
        return "is being handed over; wait for it"
    return f"is being replaced ({ship['replacement']['cancelling']} is cancelled)"


def _fix(ship: dict[str, Any], pools: set[str]) -> list[dict[str, Any]]:
    """Requests that free a working ship: take it out of its pool, or stop its operation (the old routes, until the
    lifecycle routes of design step 5)."""
    op = ship["operation_id"]
    if ship["state"] != "working":
        return []
    out = []
    if op in pools and not ship["lent"]:
        out.append({"label": "take it out of its operation", "method": "POST", "path": f"/pools/{op}/ships/remove",
                    "body": {"ships": [ship["symbol"]]}})
    return [*out, {"label": "stop its operation", "method": "POST", "path": f"/actors/{op}/cancel", "body": None}]
