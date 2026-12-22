"""The one entry point: read the facts, judge them."""
from typing import Any, Iterable

from scripts.startup.checks.extraction import judge_extractors
from scripts.startup.checks.feeds import judge_feeds
from scripts.startup.checks.finding import CheckThresholds, Finding
from scripts.startup.checks.gate import judge_materials, judge_pile
from scripts.startup.checks.observe import observe
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def check(obs: Observation, progress: Progress, reader: Any, cfg: StartupConfig, state: dict,
          th: CheckThresholds = CheckThresholds(), operations: Iterable[dict] | None = None) -> list[Finding]:
    """The findings that hold now. `state` (JSON-ready) is updated in place; persist it. `operations`: the
    dispatcher's `operations(finished=True)`, so feeds that ended between two calls count (default: the running ones
    of `obs`)."""
    facts = observe(obs, progress, reader, cfg, th, obs.operations.values() if operations is None else operations)
    part = {name: state.setdefault(name, {}) for name in ("feeds", "pile", "materials", "extractors")}
    return [*judge_feeds(facts.now, facts.feeds, part["feeds"], th),
            *judge_pile(facts.now, facts.gate, part["pile"], cfg, th),
            *judge_materials(facts.now, facts.materials, part["materials"], th),
            *judge_extractors(facts.now, facts.extractors, part["extractors"], th)]
