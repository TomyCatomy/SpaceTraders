"""The reads behind the checks: the observation and the cache, never the API."""
from typing import Any, Iterable

from scripts.startup.checks.facts import Facts
from scripts.startup.checks.finding import CheckThresholds
from scripts.startup.checks.observe_extraction import observe_extractors
from scripts.startup.checks.observe_feeds import observe_feeds
from scripts.startup.checks.observe_gate import observe_gate, observe_materials
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress


def observe(obs: Observation, progress: Progress, reader: Any, cfg: StartupConfig, th: CheckThresholds,
            operations: Iterable[dict]) -> Facts:
    facts = Facts(now=obs.now)
    facts.feeds = observe_feeds(obs, reader, th, operations)
    if progress.phase.at_least(Phase.FLEET) and obs.gate_complete is not True:
        facts.gate = observe_gate(obs, reader)
        facts.materials = observe_materials(obs, reader, th)
    facts.extractors = observe_extractors(obs, reader)
    return facts
