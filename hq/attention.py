"""The attention list of `GET /overview`: what needs a look, each with the requests that deal with it (pure)."""
from datetime import datetime, timedelta
from typing import Any

from runtime.budget import waiting_claims

WAITING_TOO_LONG = timedelta(minutes=30)  # an operation waiting this long is worth a look
FAILURE_WINDOW = timedelta(hours=24)  # a failed operation stays listed this long


def attention(stalled: dict[str, Any], operations: list[dict[str, Any]], automation: dict[str, Any],
              now: datetime, budget: Any = None) -> list[dict[str, Any]]:
    """Stalled actors and idle ships (the stalled view), recent failures, long-waiting operations, and idle ships
    with automation off, operations below their target (while a purchase is open, stuck on one, or with no idle ship
    that fits). Still to come: rules matching nothing."""
    items = [_stalled_actor(a) for a in stalled["actors"]]
    items += _idle_ships(stalled["ships"], automation)
    items += [_failed(o) for o in operations if _recent_failure(o, now)]
    items += [_waiting(o) for o in operations if _waiting_long(o, now)]
    items += [_below_target(o) for o in operations if (o.get("target") or {}).get("shortfall")]
    items += [] if budget is None else [_on_cash(c) for c in waiting_claims(budget)]
    return items


def request(label: str, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"label": label, "method": method, "path": path, "body": body}


def _item(code: str, kind: str, subject: str | None, message: str, *fix: dict[str, Any]) -> dict[str, Any]:
    return {"code": code, "subject": {"kind": kind, "id": subject}, "message": message, "fix": list(fix)}


def _stop(actor_id: str) -> dict[str, Any]:
    return request("stop it", "DELETE", f"/operations/{actor_id}")


def _stalled_actor(actor: dict[str, Any]) -> dict[str, Any]:
    ships = ", ".join(actor["ships"]) or "no ship"
    return _item("stalled_operation", "operation", actor["actor_id"],
                 f"{actor['kind']} ({ships}) made no progress in {actor['idle_steps']} steps: {actor['reason']}",
                 _stop(actor["actor_id"]))


def _idle_ships(ships: list[dict[str, Any]], automation: dict[str, Any]) -> list[dict[str, Any]]:
    idle = [s for s in ships if not s["held"]]  # a held ship is idle on purpose
    if idle and not automation.get("enabled", True):
        names = ", ".join(s["ship"] for s in idle)
        return [_item("automation_off", "automation", None, f"automation is off and {names} sit idle",
                      request("turn automation on", "PATCH", "/automation", {"enabled": True}))]
    return [_item("idle_ship", "ship", s["ship"], f"{s['ship']} has been idle since {s['since']}: {s['reason']}",
                  request("hold it", "POST", "/fleet/ships/hold", {"ships": [s["ship"]]})) for s in idle]


def _recent_failure(operation: dict[str, Any], now: datetime) -> bool:
    return (operation["status"] == "failed" and operation["finished_at"] is not None
            and now - datetime.fromisoformat(operation["finished_at"]) <= FAILURE_WINDOW)


def _failed(operation: dict[str, Any]) -> dict[str, Any]:
    reason = (operation["outcome"] or {}).get("reason") or "no reason recorded"
    return _item("operation_failed", "operation", operation["id"], f"{operation['title']} failed: {reason}",
                 request("see why", "GET", f"/operations/{operation['id']}"))


def _waiting_long(operation: dict[str, Any], now: datetime) -> bool:
    waiting = operation["waiting_on"]
    return (operation["status"] == "waiting" and waiting is not None and waiting["since"] is not None
            and not waiting.get("parked")  # parked by design (a stay, a stand-by): where it is, not a problem
            and now - datetime.fromisoformat(waiting["since"]) >= WAITING_TOO_LONG)


def _waiting(operation: dict[str, Any]) -> dict[str, Any]:
    reason = operation["waiting_on"]["reason"]
    return _item("operation_waiting", "operation", operation["id"],
                 f"{operation['title']} has been waiting since {operation['waiting_on']['since']}: {reason}",
                 _stop(operation["id"]))


def _below_target(operation: dict[str, Any]) -> dict[str, Any]:
    """An operation short of its target: buying for it (a purchase is open), stuck on a purchase that did not go
    through, or waiting for an idle ship that fits."""
    target, subject = operation["target"], operation["id"]
    code = "target_buying" if target["order"] else "target_cannot_buy" if target["last_error"] else "target_below"
    return _item(code, "operation", subject, f"{operation['title']}: {target['message']}",
                 request("clear the target", "PATCH", f"/operations/{subject}", {"target": {}}))


def _on_cash(claim) -> dict[str, Any]:
    """A spender held back for want of credits: the budget says why and where it ranks."""
    where = f"rank {claim.rank}" if claim.rank is not None else "trading cash"
    return _item("waiting_on_cash", "budget", claim.key,
                 f"{claim.reason or claim.key} waits for credits ({where}, needs {claim.need}): {claim.waiting}",
                 request("see the budget", "GET", "/budget"))
