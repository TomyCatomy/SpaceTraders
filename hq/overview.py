"""Composing `GET /overview` from the views that exist: ledger, fleet, operations, stalled (pure composition)."""
from collections import Counter
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from actors.dispatcher import SHIP_STATES
from hq.attention import attention
from hq.services import HQServices
from hq.stalled_schemas import DEFAULT_STALLED_MINUTES, StalledCounts
from hq.usage_schemas import UsageTotalsView
from runtime.budget import budget_view


def compose(hq: HQServices) -> dict[str, Any]:
    now = hq.clock.now()
    dispatcher = hq.dispatcher
    stalled = dispatcher.stalled(DEFAULT_STALLED_MINUTES)
    operations = dispatcher.operations(finished=True)
    running = [o for o in operations if o["status"] not in ("done", "failed", "stopped")]
    ships = Counter(s["state"] for s in dispatcher.fleet_ships())
    return {"credits": credits_of(hq), "net_per_hour": _net_per_hour(hq),
            "ships_by_state": {k: ships[k] for k in SHIP_STATES},
            "operations_by_status": dict(Counter(o["status"] for o in running)),
            "operations": _operations(hq, running), "stalled": StalledCounts.of(stalled),
            "attention": attention(stalled, operations, dispatcher.automation(), now, _budget(hq)),
            "api_load": _api_load(hq)}


def _budget(hq: HQServices):
    return None if hq.budget is None else budget_view(hq.budget, credits_of(hq))


def credits_of(hq: HQServices) -> int | None:
    cached = hq.cache.agent(hq.agent_symbol) if hq.cache is not None else None
    return cached.value.credits if cached is not None else None


def _net_per_hour(hq: HQServices) -> dict[str, float] | None:
    if hq.cache is None:
        return None
    now = hq.clock.now()
    hour = hq.cache.ledger_groups([], now - timedelta(hours=1)).total.net
    day = hq.cache.ledger_groups([], now - timedelta(hours=24)).total.net
    return {"last_hour": float(hour), "last_24h": day / 24}


def _operations(hq: HQServices, running: list[dict[str, Any]]) -> list[dict[str, Any]]:
    nets = {}
    if hq.cache is not None:
        rows = hq.cache.ledger_groups(["actor_id"], hq.clock.now() - timedelta(hours=1)).rows
        nets = {r.keys["actor_id"]: r.net for r in rows}
    return [{"id": o["id"], "kind": o["kind"], "title": o["title"], "status": o["status"], "ships": len(o["ships"]),
             "net_last_hour": nets.get(o["id"], 0)} for o in running]


def _api_load(hq: HQServices) -> dict[str, Any] | None:
    if hq.scheduler is None:
        return None
    load = asdict(hq.scheduler.stats())
    if hq.api_usage is not None:
        load["recorded"] = UsageTotalsView.model_validate(hq.api_usage.totals()).model_dump()
    return load
