"""Which gate materials are still worth feeding: what is left of one must be worth enough for feeding to pay."""
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress


def feed_needs(obs: Observation, progress: Progress, cfg: StartupConfig) -> dict[str, int] | None:
    """`obs.gate_needs` with 0 for a material whose rest (units x resting price) is under `feed_min_value`: its chain
    is fed no more. A material whose price is unknown counts in full."""
    if obs.gate_needs is None or progress.plan is None:
        return obs.gate_needs
    prices = {m.good: price_now(obs, m) or obs.resting.get(m.good) or m.resting or (m.maker and m.maker.price)
              for m in progress.plan.materials}
    return {good: units if prices.get(good) is None or units * prices[good] >= cfg.feed_min_value else 0
            for good, units in obs.gate_needs.items()}


def price_now(obs: Observation, material) -> int | None:
    """What the material's maker asks now; None while that is not known."""
    quote = None if material.maker is None else obs.quotes.get((material.maker.market, material.good))
    return None if quote is None else quote.purchase_price


def loss_cap(obs: Observation, progress: Progress, cfg: StartupConfig, good: str) -> int:
    """The most a feed of `good`'s chain may lose per input unit: `feed_premium_share` of what the gate material
    costs above its resting price (that is what feeding can save), at least `feed_loss_per_unit`."""
    material = next((m for m in progress.plan.materials if m.good == good), None)
    price = None if material is None else price_now(obs, material)
    resting = obs.resting.get(good) or (material and material.resting)
    if price is None or not resting:
        return cfg.feed_loss_per_unit
    return max(cfg.feed_loss_per_unit, round(cfg.feed_premium_share * (price - resting)))
