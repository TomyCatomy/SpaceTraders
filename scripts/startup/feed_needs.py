"""Which gate materials are still worth feeding: what is left of one must be worth enough for feeding to pay."""
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def feed_needs(obs: Observation, progress: Progress, cfg: StartupConfig) -> dict[str, int] | None:
    """`obs.gate_needs` with 0 for a material whose rest (units x resting price) is under `feed_min_value`: its chain
    is fed no more. A material whose price is unknown counts in full."""
    if obs.gate_needs is None or progress.plan is None:
        return obs.gate_needs
    prices = {m.good: obs.resting.get(m.good) or m.resting or (m.maker and m.maker.price)
              for m in progress.plan.materials}
    return {good: units if prices.get(good) is None or units * prices[good] >= cfg.feed_min_value else 0
            for good, units in obs.gate_needs.items()}
