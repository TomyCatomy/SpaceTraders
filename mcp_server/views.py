"""Per-view shapes: what an agent needs from a list row, the rest is a `detail=true` away."""
from typing import Any

from mcp_server.compact import dump

FIX_BODY_MAX = 120


def ship_row(ship: dict[str, Any]) -> dict[str, Any]:
    fuel, cargo = ship.get("fuel") or {}, ship.get("cargo") or {}
    return {"symbol": ship["symbol"], "state": ship["state"], "operation": ship.get("operation_id"),
            "kind": ship.get("operation_kind"), "role": ship.get("role"),
            "at": (ship.get("location") or {}).get("waypoint"), "nav": (ship.get("nav") or {}).get("status"),
            "fuel": f"{fuel.get('current')}/{fuel.get('capacity')}" if fuel else None,
            "cargo": f"{cargo.get('units')}/{cargo.get('capacity')}" if cargo else None,
            "held": ship.get("held_reason"), "incoming": ship.get("incoming")}


def ships(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [ship_row(s) for s in rows]


def is_command_result(answer: Any) -> bool:
    """HQ's `CommandResult` (every command route answers with one): it carries the actor's whole state."""
    return isinstance(answer, dict) and {"ok", "actor_ids", "finishing", "cancelled"} <= answer.keys()


def confirmation(result: dict[str, Any], changed: dict[str, Any] | None = None) -> dict[str, Any]:
    """A command's short answer: ok, the operation, the ships it touched and what was changed (no state dump)."""
    others = [a for a in result.get("actor_ids") or [] if a != result.get("actor_id")]
    return {"ok": result["ok"], "operation_id": result.get("actor_id"), "ships": result.get("ships"),
            "finishing": result.get("finishing"), "cancelled": result.get("cancelled"), "also": others,
            "changed": changed, "more": "detail=true for HQ's full answer"}


def operation_row(op: dict[str, Any]) -> dict[str, Any]:
    members = [f"{m['ship']}:{m['role']}" + ("(lent)" if m.get("lent") else "") for m in op.get("ships", [])]
    return {"id": op["id"], "kind": op["kind"], "title": op.get("title"), "status": op["status"],
            "waiting": (op.get("waiting_on") or {}).get("reason"), "ships": members,
            "outcome": op.get("outcome"), "target": op.get("target"), "labels": op.get("labels")}


def member_row(member: dict[str, Any]) -> dict[str, Any]:
    """A member: role, site, state and where it is; a lent ship with `lent_from` (the lender) or `lent_to`."""
    keys = ("ship", "role", "site", "lent_from", "lent_to", "state")
    return {**{k: member.get(k) for k in keys}, "at": (member.get("location") or {}).get("waypoint")}


def members(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [member_row(m) for m in rows]


def operations(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [operation_row(o) for o in rows]


def operation(op: dict[str, Any]) -> dict[str, Any]:
    """One operation: its row, its params and the last lifecycle entries."""
    return {**operation_row(op), "params": op.get("params"), "history": (op.get("history") or [])[-5:],
            "loans": op.get("loans"), "orders": op.get("orders"), "origin": op.get("origin"), "phase": op.get("phase"),
            "waiting_since": (op.get("waiting_on") or {}).get("since"), "last_error": op.get("last_error"),
            **({"contract": op["contract"]} if op.get("contract") else {})}


def kind_row(kind: dict[str, Any]) -> dict[str, Any]:
    """A kind without its params schema: the param names (`*` marks the live ones) and the roles."""
    props = (kind.get("params_schema") or {}).get("properties", {})
    params = [name + ("*" if spec.get("x-live") else "") for name, spec in props.items()]
    roles = {n: f"{r['min']}-{r['max'] if r['max'] is not None else 'n'}{'' if r.get('live') else ' fixed'}"
             for n, r in (kind.get("roles") or {}).items()}
    return {"kind": kind["kind"], "title": kind.get("title"), "description": kind.get("description"), "roles": roles,
            "params": params, "limits": kind.get("limits"), "run_mode": kind.get("run_mode"),
            "startable": kind.get("startable")}


def kinds(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [kind_row(k) for k in rows]


def prospects(data: dict[str, Any]) -> dict[str, Any]:
    """Prospect lists without their `assumptions` block."""
    if not isinstance(data, dict):
        return data
    return {k: v for k, v in data.items() if k != "assumptions"}


def overview(data: dict[str, Any]) -> dict[str, Any]:
    out = {**data, "operations": [{k: o.get(k) for k in ("id", "kind", "title", "status", "ships", "net_last_hour")}
                                  for o in data.get("operations", [])]}
    if data.get("attention"):
        out["attention"] = attention(data["attention"])
    return out


def attention(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Identical items (same code, subject and message) once with a `count`; fix bodies trimmed."""
    seen: dict[str, dict[str, Any]] = {}
    for item in items:
        key = dump({k: item.get(k) for k in ("code", "subject", "message")})
        if key in seen:
            seen[key]["count"] = seen[key].get("count", 1) + 1
        else:
            seen[key] = {**item, "fix": [_fix(f) for f in item.get("fix") or []]}
    return list(seen.values())


def _fix(fix: dict[str, Any]) -> dict[str, Any]:
    """A fix request with its body kept only when short (`detail=true` has it whole)."""
    body = fix.get("body")
    size = len(dump(body)) if body else 0
    return {**fix, "body": body if size <= FIX_BODY_MAX else f"(+{size} chars, detail=true)"}


def extraction_site(site: dict[str, Any]) -> dict[str, Any]:
    """A ranked extraction site: value, rate and how each given ship reaches it."""
    keys = ("waypoint", "type", "mode", "surveys", "credits_per_hour", "value_per_unit", "yield_units",
            "reachable", "trip_seconds", "market_here", "sell_here_markets")
    return {**{k: site.get(k) for k in keys}, "access": [reach(a) for a in site.get("access") or []]}


def reach(access: dict[str, Any]) -> dict[str, Any]:
    keys = ("ship", "how", "reachable", "fuel_units", "seconds", "leave_seconds")
    return {k: access.get(k) for k in keys}
