"""What every phase uses: one-off reads (fetch actors) and keeping the cached credits fresh."""
from dataclasses import replace

from actors.fetch import FetchAgentState
from runtime.state import BaseState
from scripts.startup.actions import Action, start, wait
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress

GATE_COMPLETE, TARGET_REACHED, EXTRACTION_SKIPPED = "gate_complete", "target_reached", "extraction_skipped"


def fetch(obs: Observation, progress: Progress, cfg: StartupConfig, key: str, text: str, state: BaseState) -> Action:
    """A one-off read (a fetch actor; its answer goes into the cache), unless one runs or was started lately."""
    since = progress.since(key, obs.now)
    if state.kind in obs.running_kinds() or (since is not None and since < cfg.fetch_retry):
        return wait(key, f"waiting for: {text}")
    return start(key, text, state)


def refresh_agent(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """Every phase: keep the cached credits at most `agent_refresh` old (one GET /my/agent)."""
    age = None if obs.agent_at is None else (obs.now - obs.agent_at).total_seconds()
    if age is not None and age < cfg.agent_refresh:
        return []
    action = fetch(obs, progress, cfg, "fetch:agent", "re-read the agent (credits)", FetchAgentState())
    return [replace(action, quiet=True)]


def extracting(obs: Observation) -> set[str]:
    """Every ship a running extraction operation holds."""
    return {ship for state in obs.of_kind("extraction") for ship in state.all_ships()}
