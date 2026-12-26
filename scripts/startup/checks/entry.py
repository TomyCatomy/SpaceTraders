"""The one entry point: read the facts, judge them."""
from dataclasses import replace
from datetime import datetime
from typing import Any, Iterable

from scripts.startup.checks.extraction import judge_extractors
from scripts.startup.checks.feeds import judge_feeds
from scripts.startup.checks.finding import CheckThresholds, Finding
from scripts.startup.checks.gate import judge_materials, judge_pile
from scripts.startup.checks.observe import observe
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def _forget_after_a_gap(state: dict, now: datetime, th: CheckThresholds) -> None:
    """The clocks count watched time only: after a stop or an outage everything starts afresh."""
    last = state.get("at")
    if last is not None and (now - datetime.fromisoformat(last)).total_seconds() > th.gap_seconds:
        state.clear()
    state.setdefault("from", now.isoformat())
    state["at"] = now.isoformat()


def _watched(feeds: dict, since: datetime) -> dict:
    """A feed's clock starts no earlier than the watch did."""
    return {label: replace(fact, started=max(fact.started, since)) if fact.started else fact
            for label, fact in feeds.items()}


def check(obs: Observation, progress: Progress, reader: Any, cfg: StartupConfig, state: dict,
          th: CheckThresholds = CheckThresholds(), operations: Iterable[dict] | None = None) -> list[Finding]:
    """The findings that hold now. `state` (JSON-ready) is updated in place; persist it. `operations`: the
    dispatcher's `operations(finished=True)`, so feeds that ended between two calls count (default: the running ones
    of `obs`)."""
    facts = observe(obs, progress, reader, cfg, th, obs.operations.values() if operations is None else operations)
    _forget_after_a_gap(state, obs.now, th)
    part = {name: state.setdefault(name, {}) for name in ("feeds", "pile", "materials", "extractors")}
    feeds = _watched(facts.feeds, datetime.fromisoformat(state["from"]))
    return [*judge_feeds(facts.now, feeds, part["feeds"], th),
            *judge_pile(facts.now, facts.gate, part["pile"], cfg, th),
            *judge_materials(facts.now, facts.materials, part["materials"], th),
            *judge_extractors(facts.now, facts.extractors, part["extractors"], th)]
