"""The feed operations' reads: the operation list, the running actors and the ledger's sales (`obs.feed_sales`)."""
from datetime import datetime
from typing import Any, Iterable

from runtime.stalled import parked_note
from scripts.startup.checks.facts import FeedFact
from scripts.startup.checks.finding import CheckThresholds
from scripts.startup.feeders import FEED_LABEL
from scripts.startup.observe import Observation


def observe_feeds(obs: Observation, th: CheckThresholds,
                  operations: Iterable[dict]) -> dict[str, FeedFact]:
    running = {s.actor_id: s for s in obs.running if s.kind == "supply_plan"}
    feeds: dict[str, FeedFact] = {}
    for op in operations:
        label = next((x for x in op.get("labels") or [] if x.startswith(FEED_LABEL)), None)
        finished = _time(op.get("finished_at"))
        if label is None or (finished and (obs.now - finished).total_seconds() > th.feed_forget):
            continue
        fact, state = feeds.setdefault(label, FeedFact()), running.get(op["id"])
        sold = obs.feed_sales.get((op["id"], label.removeprefix(FEED_LABEL)), 0)
        fact.delivered[op["id"]] = max(sold, getattr(state, "sold", 0))
        fact.started = min(filter(None, (fact.started, _time(op.get("started_at")))), default=None)
        if finished is None and op.get("status") != "paused":
            _note_active(fact, op, state)
    return feeds


def _note_active(fact: FeedFact, op: dict, state: Any) -> None:
    fact.active = True
    if state is None:
        fact.why = f"the operation is {op.get('status')} (its ship may still be bought or handed over)"
        return
    fact.extracts = state.source == "extract"
    fact.why = parked_note(state) or state.reason or state.last_error


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None
