"""The report's credits samples."""
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def sample_credits(progress: Progress, obs: Observation, cfg: StartupConfig, force: bool = False) -> None:
    """One sample every `sample_every` seconds (`force`: now)."""
    samples = progress.credits
    if obs.credits is None or (samples and samples[-1][0] == obs.now):
        return
    if force or not samples or (obs.now - samples[-1][0]).total_seconds() >= cfg.sample_every:
        samples.append((obs.now, obs.credits))
